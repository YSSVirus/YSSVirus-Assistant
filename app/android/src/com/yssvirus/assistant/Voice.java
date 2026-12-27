package com.yssvirus.assistant;

import android.content.Context;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Bundle;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.util.Base64;

import java.io.ByteArrayOutputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/**
 * Voice for the phone app (web/js/voice.js calls it through the bridge). A WebView only allows the microphone on
 * https, and the AI PC is reached over plain http on the home network, so the app records itself: 16 kHz mono
 * 16-bit PCM, wrapped as a WAV file and handed to the page, which sends it to the AI PC to be turned into text.
 * Nothing is saved on the phone. Answers are read aloud with the phone's own text-to-speech.
 * Two ways: stream (0.2.2+, what the page uses): every quarter second the new sound goes to the page as it is
 * recorded, up to 10 minutes; the page cuts it into pieces at pauses, has each turned into text while you
 * talk and decides when you've finished (web/js/voice.js). Whole (older pages): one WAV at the end; hands-free stops
 * 1.4 s after speech ends, gives up after 8 s with no speech, never longer than 2 minutes.
 */
final class Voice {
    interface Sink {
        void audio(String wavBase64);
        void pcm(String pcmBase64);   // stream: 16 kHz mono 16-bit little-endian samples, as recorded
        void ended();                 // stream: recording stopped (by the page, or the microphone went away)
        void error(String message);
        void spoken();
    }

    private static final int RATE = 16000, MAX_MS = 120_000, SILENCE_MS = 1400, NO_SPEECH_MS = 8000;

    private final Context ctx;
    private final Sink sink;
    private volatile boolean recording, cancelled;
    private Thread thread;
    private TextToSpeech tts;
    private boolean ttsReady, voicePicked;
    private String pending;
    private float pendingRate = 1f;

    Voice(Context ctx, Sink sink) { this.ctx = ctx.getApplicationContext(); this.sink = sink; }

    boolean recording() { return recording; }

    /** Needs the RECORD_AUDIO permission already granted. */
    synchronized void start(boolean handsFree, boolean stream) {
        if (recording) return;
        int min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
        final AudioRecord rec;
        try {
            rec = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, Math.max(min, RATE));
            if (rec.getState() != AudioRecord.STATE_INITIALIZED) { rec.release(); sink.error("The microphone didn't start."); return; }
        } catch (SecurityException e) {
            sink.error("The app isn't allowed to use the microphone (Android settings > Apps > YSSVirus Assistant > Permissions).");
            return;
        }
        recording = true;
        cancelled = false;
        thread = new Thread(() -> { if (stream) stream(rec); else run(rec, handsFree); }, "voice-record");
        thread.start();
    }

    void stop() { recording = false; }

    void cancel() { cancelled = true; recording = false; }

    /** Sends the sound to the page every 250 ms until stop/cancel, 10 minutes at most (a safety stop); the page decides when you've finished. */
    private void stream(AudioRecord rec) {
        short[] buf = new short[4000]; // 250 ms
        byte[] out = new byte[8000];
        try {
            rec.startRecording();
            long t0 = System.currentTimeMillis();
            while (recording) {
                if (System.currentTimeMillis() - t0 > 10 * 60 * 1000L) break; // safety stop: 10 minutes at most
                int n = 0;
                while (n < buf.length && recording) {
                    int r = rec.read(buf, n, buf.length - n);
                    if (r < 0) throw new IllegalStateException("the microphone stopped (" + r + ")");
                    n += r;
                }
                if (n == 0) continue;
                for (int i = 0; i < n; i++) { out[2 * i] = (byte) (buf[i] & 0xff); out[2 * i + 1] = (byte) ((buf[i] >> 8) & 0xff); }
                if (!cancelled) sink.pcm(Base64.encodeToString(out, 0, 2 * n, Base64.NO_WRAP));
            }
        } catch (Exception e) {
            sink.error("Recording stopped: " + e.getMessage());
        } finally {
            recording = false;
            try { rec.stop(); } catch (Exception ignored) { }
            rec.release();
            sink.ended();
        }
    }

    private void run(AudioRecord rec, boolean handsFree) {
        ByteArrayOutputStream pcm = new ByteArrayOutputStream();
        short[] buf = new short[1600]; // 100 ms
        long t0 = System.currentTimeMillis(), quietSince = 0;
        double floor = 0;
        boolean heard = false;
        try {
            rec.startRecording();
            while (recording) {
                int n = rec.read(buf, 0, buf.length);
                if (n <= 0) continue;
                double sum = 0;
                for (int i = 0; i < n; i++) {
                    pcm.write(buf[i] & 0xff);
                    pcm.write((buf[i] >> 8) & 0xff);
                    double x = buf[i] / 32768.0;
                    sum += x * x;
                }
                double rms = Math.sqrt(sum / n);
                long t = System.currentTimeMillis() - t0;
                if (t > MAX_MS) break;
                if (t < 500) { floor = Math.max(floor, rms); continue; }
                boolean speech = rms > Math.max(0.02, floor * 2.5);
                if (speech) { heard = true; quietSince = 0; }
                else if (heard && quietSince == 0) quietSince = System.currentTimeMillis();
                if (handsFree) {
                    if (heard && quietSince > 0 && System.currentTimeMillis() - quietSince > SILENCE_MS) break;
                    if (!heard && t > NO_SPEECH_MS) { cancelled = true; break; }
                }
            }
        } catch (Exception e) {
            cancelled = true;
            sink.error("Recording stopped: " + e.getMessage());
        } finally {
            recording = false;
            try { rec.stop(); } catch (Exception ignored) { }
            rec.release();
        }
        if (cancelled) {
            if (handsFree) sink.error("Didn't hear anything, so the conversation ended.");
            return;
        }
        sink.audio(Base64.encodeToString(wav(pcm.toByteArray()), Base64.NO_WRAP));
    }

    static byte[] wav(byte[] pcm) {
        ByteArrayOutputStream out = new ByteArrayOutputStream(44 + pcm.length);
        writeStr(out, "RIFF"); writeInt(out, 36 + pcm.length); writeStr(out, "WAVE");
        writeStr(out, "fmt "); writeInt(out, 16); writeShort(out, 1); writeShort(out, 1);
        writeInt(out, RATE); writeInt(out, RATE * 2); writeShort(out, 2); writeShort(out, 16);
        writeStr(out, "data"); writeInt(out, pcm.length);
        out.write(pcm, 0, pcm.length);
        return out.toByteArray();
    }

    private static void writeStr(ByteArrayOutputStream o, String s) { for (int i = 0; i < s.length(); i++) o.write(s.charAt(i)); }
    private static void writeInt(ByteArrayOutputStream o, int v) { for (int i = 0; i < 4; i++) o.write((v >> (8 * i)) & 0xff); }
    private static void writeShort(ByteArrayOutputStream o, int v) { o.write(v & 0xff); o.write((v >> 8) & 0xff); }

    // ---------------------------------------------------------------- reading aloud

    synchronized void speak(String text, float rate) {
        if (tts == null) {
            pending = text;
            pendingRate = rate;
            tts = new TextToSpeech(ctx, status -> {
                synchronized (Voice.this) {
                    ttsReady = status == TextToSpeech.SUCCESS;
                    if (!ttsReady) { sink.error("This phone has no text-to-speech voice installed."); sink.spoken(); return; }
                    tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
                        @Override public void onStart(String id) { }
                        @Override public void onDone(String id) { if (id.startsWith("last")) sink.spoken(); }
                        @Override public void onError(String id) { sink.spoken(); }
                    });
                    if (pending != null) { String p = pending; pending = null; say(p, pendingRate); }
                }
            });
            return;
        }
        if (!ttsReady) { pending = text; pendingRate = rate; return; }
        say(text, rate);
    }

    private void say(String text, float rate) {
        tts.setSpeechRate(Math.max(0.5f, Math.min(2f, rate)));
        if (!voicePicked) { tts.setLanguage(Locale.getDefault()); pickVoice(); voicePicked = true; }
        List<String> parts = split(text, Math.min(3000, TextToSpeech.getMaxSpeechInputLength() - 10));
        for (int i = 0; i < parts.size(); i++) {
            String id = (i == parts.size() - 1 ? "last" : "part") + i;
            tts.speak(parts.get(i), i == 0 ? TextToSpeech.QUEUE_FLUSH : TextToSpeech.QUEUE_ADD, new Bundle(), id);
        }
        if (parts.isEmpty()) sink.spoken();
    }

    /**
     * The most natural voice installed on the phone for its language. Voices that need the internet are skipped:
     * they would send every answer to Google. (0.2.3; before, the engine's default voice, often the robotic one.)
     */
    private void pickVoice() {
        try {
            Locale want = Locale.getDefault();
            Set<android.speech.tts.Voice> all = tts.getVoices();
            if (all == null) return;
            android.speech.tts.Voice best = null;
            int bestScore = Integer.MIN_VALUE;
            for (android.speech.tts.Voice v : all) {
                if (v.isNetworkConnectionRequired()) continue;
                Set<String> f = v.getFeatures();
                if (f != null && f.contains(TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED)) continue;
                Locale l = v.getLocale();
                if (l == null || !l.getLanguage().equals(want.getLanguage())) continue;
                int score = v.getQuality() + (l.getCountry().equals(want.getCountry()) ? 50 : 0) - v.getLatency() / 10;
                if (score > bestScore) { bestScore = score; best = v; }
            }
            if (best != null) tts.setVoice(best);
        } catch (Exception ignored) {
            // keep the engine's default voice
        }
    }

    private static List<String> split(String text, int max) {
        List<String> out = new ArrayList<>();
        String rest = text.trim();
        while (rest.length() > max) {
            int cut = rest.lastIndexOf(". ", max);
            if (cut < max / 2) cut = rest.lastIndexOf(' ', max);
            if (cut <= 0) cut = max;
            out.add(rest.substring(0, cut + 1).trim());
            rest = rest.substring(cut + 1).trim();
        }
        if (!rest.isEmpty()) out.add(rest);
        return out;
    }

    synchronized void stopSpeaking() {
        pending = null;
        if (tts != null && ttsReady) tts.stop();
    }

    synchronized void close() {
        cancel();
        if (tts != null) { tts.shutdown(); tts = null; ttsReady = false; }
    }
}
