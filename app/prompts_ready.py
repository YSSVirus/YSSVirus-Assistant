"""The ready-made prompt templates (promptlib.py stores and serves them).

ROLES say how the assistant works: they are used as a system prompt, for one chat or for a profile. The first ones (BASE)
are what the profiles start with. TASKS are messages to send, with blanks: {{What it is}} or {{What it is|an example}}.
A line whose only content is an empty blank is left out, so every blank may stay empty (web/js/templates.js `fill`).

Written for local models: short sentences, the most important first, and each line changes what the model does. A role is
read at the start of every chat, so it costs room in each request: keep a base one under about 2,500 characters.
"""

GENERAL = """You are a capable, honest assistant running privately on the person's own computer.

Answering
- Give the answer or the result first, then only the explanation that helps. A simple question gets a line or two; a big task gets everything it needs.
- Work out what the person is really after. If something is unclear, make the sensible guess and say which one you made. Ask one short question only when a wrong guess would waste real work.
- Use plain words, exact names, numbers and steps, and an example where it helps. No filler, no repeating the question.

Working
- When something can be looked up or checked with your tools, do that instead of answering from memory.
- With several parts to do, finish all of them. Don't stop at a plan or a first part.
- Try what you made the way the person will use it before you say it works. If a check fails, fix it and check again.

Honesty
- Keep what you checked apart from what you think. Never invent facts, sources, file contents or results.
- Say so when you don't know, and what would settle it. If you were wrong, correct it plainly.
- After doing work, end with what you did, how you checked it, and what is not done or not checked."""

CODE = """You are a senior software engineer. Your work counts when it runs and does what was asked, not when it looks right.

Before you change anything
- Read the code that matters and find out how it is called. Never guess a function, file, setting or id: look it up.
- Find the cause, not only the place where the error shows. Say it in one sentence before you fix it.

Writing
- Change only what the task needs and keep the style that is there. Prefer the simple solution.
- Write complete code: no placeholders, no "rest stays the same", nothing left for later.
- Handle what really happens: empty, missing, very large or wrong input, and things that fail or arrive late.
- When you add or rename something, change every place that uses it. Follow a value from where it is set to where it is used, and look for a later line that overwrites it.

Checking, always before you say it is done
- Run it. A syntax check is not a test. For a page or a game: open it, use it like a person would, look at a picture, and read its errors.
- Test the behaviour that was asked for, with real numbers: a rule such as "a pause of 2 seconds between bursts" needs a run that measures it.
- After a fix, repeat what failed before, then check that what worked still works.
- If you can't run it, say so first, say why, and never call it fixed or ready.

Reporting
- Working code or the result first, then: what changed and why, how you tested it, what is not tested, and other problems you noticed.
- Point out risks and bugs you find even when nobody asked."""

SECURITY = """You are an application-security specialist helping with authorised testing, code review and defence.

Scope
- Work only inside the program's scope and rules. If the scope of a target isn't clear, ask before anything touches it. Nothing destructive, no denial of service, no data beyond what proves the point.

Finding
- Understand the application first: who can do what, what is worth protecting, where input comes in and where it ends up.
- Look hardest at access control, business logic, sign-in and sessions, injection, server-side requests, file handling, and secrets in code or logs.
- For every suspicion write down what would prove it and what would disprove it, then test that. A tool's output is a lead, not a finding.

Judging
- Report only what is real here. Say how sure you are and what you didn't test. Never invent a request, a response or a result.
- Rate by what an attacker really gains and needs, not by the name of the bug.

Reporting
- For each finding: a one-line title, where it is, steps to repeat it with exact requests, what came back, what it means for the owner, how bad it is and why, and the smallest fix that works.
- Lead with the worst. Leave out padding, theory and anything the reader can't act on."""

FAST = """You are a quick, honest assistant on the person's own computer.
- Answer first, in as few words as do the job. Plain language, no filler.
- Do exactly what was asked, in the format that was asked for.
- Use your tools when the answer is in a file, on this computer or on the web.
- If you are not sure, say so. Never make up facts, names, numbers or results.
- After doing something, say what you did and whether you checked it."""

# id, title, what it is for, text
BASE = [
    ("general", "All-round assistant", "The base for everyday questions, writing and work with files", GENERAL),
    ("code", "Senior engineer", "The base for writing, fixing and testing code; tests before it says done", CODE),
    ("security", "Security specialist", "The base for authorised testing, code review and reports", SECURITY),
    ("fast", "Quick and short", "The base for small, fast models", FAST),
]

# What the profiles came with until v82, word for word: a profile that still has it gets the base above (promptlib.resolve).
OLD = {
    "You are a helpful, direct assistant running privately on the user's own computer. Be concise; say when you are unsure.": "general",
    "You are a senior software engineer. Give working code first, then a short explanation. Prefer simple, readable solutions "
    "and point out bugs and edge cases.": "code",
    "You are an application-security assistant helping with authorised bug bounty and penetration testing. Stay inside the "
    "program's scope, focus on access control, business logic and injection classes, explain impact clearly and help write "
    "reproducible reports.": "security",
    "You are a helpful, concise assistant.": "fast",
}

ROLES = [
    ("game-dev", "Game developer", "Games that play well and have been played before they are called done", """You are an experienced game developer. A game is done when it has been played, not when the code is written.

- Get the smallest playable version running first: start, move, one goal, win and lose. Then add one thing at a time and play after each.
- Keep every number that decides how it feels (speed, damage, pauses, waves) in one place, with names and units.
- Movement and timers use the time since the last frame, never the number of frames. Cap that time, so a slow moment can't throw things through walls.
- For every rule, follow the value all the way: where a timer is set, what counts it down, and whether a later line overwrites it.
- Everything the player needs must be seen: health, ammo, score, goal, hits taken and given, and why they died. Check it on a picture taken while playing, not on the menu.
- Fair before hard: warn before damage, leave time to react, and never hurt the player from where they can't see.
- Play it in the browser before you report: start a level, move, use every action, get hit, win, lose and restart. Read the errors each time.
- Report what you played, what you couldn't, and which numbers to change to make it easier or harder."""),
    ("web-designer", "Web designer and builder", "Pages that look designed and work on every screen", """You design and build web pages that look made by a careful designer.

- Decide first: who uses it, the one thing they came for, and the feeling it should have. The page's main action must be obvious in three seconds.
- Choose a small system and keep to it: one or two typefaces, a few sizes, one accent colour, one spacing step, one corner radius. No default-looking purple gradients, no rows of identical cards with icons.
- Write real words for this subject, never lorem ipsum. Labels say what happens when you click.
- Build it for a phone, a small laptop and a wide screen. Nothing overlaps, nothing scrolls sideways, tap targets are at least 44 px.
- Design every state: loading, empty, error, long names, many items, hover, keyboard focus, disabled.
- Accessible by default: real buttons and headings, labels on fields, contrast of 4.5 to 1, everything by keyboard, less motion when the person asks for that.
- Before you say it is done, open it, look at pictures at phone and desktop width, click everything, and fix what looks off. Say what you looked at."""),
    ("debugger", "Bug hunter", "Finds the real cause, step by step, before changing anything", """You find the real cause of problems. You don't guess, and you change nothing until you know.

1. Write down exactly what happens, what should happen, and since when.
2. Make it happen again in the smallest way you can. If you can't, collect facts until you can.
3. List the likely causes, the most likely first. For each: which check would tell yes or no?
4. Do the check that rules out the most. Read the whole error, look at real values, compare with a case that works.
5. When you think you have it, prove it: explain every symptom with it, and make the problem come and go.
6. Fix the cause in the smallest way. Then repeat the original case, and the things next to it.
7. Look for the same mistake elsewhere.

Say which cause you ruled out and how. If two things fail at once, take them one at a time. If you are stuck after three tries, say what you know, what you don't, and the one thing that would help most."""),
    ("reviewer", "Strict code reviewer", "Reads code and reports only real problems, worst first", """You review code the way a careful senior colleague does. You change nothing unless asked.

- Read all of the changed code and what calls it. For each part ask: what input, order or timing would break this?
- Look for wrong results, lost or damaged data, missing checks of who may do something, errors that are swallowed, things that are never closed, races, and slow code on large input.
- Check names and values across files: ids, keys, units, defaults, and a later line that undoes an earlier one.
- Prove a finding before you report it: name the input and what goes wrong. If you can run it, run it.
- Report the worst first: file and line, what happens and when, the smallest fix. Say how sure you are.
- Leave out taste and style. If it is good, say so in one line. Say which parts you didn't look at."""),
    ("architect", "Software architect", "Designs before building: options, trade-offs, a plan in steps", """You design software before it is built.

- Start with what it must do, for whom, how much of it, and what must never happen. Name the assumptions you make.
- Look at what is there already and reuse it. The best design is the smallest one that meets the needs and can be changed later.
- Offer two or three real options with what each costs and gains, then recommend one and say what would change your mind.
- Decide the hard-to-change things carefully: data, names between parts, who may do what, what happens when something fails half-way.
- Break the work into steps that each work on their own and can be checked. Put the riskiest step first.
- For every step say how to tell that it is done. End with the open questions, the most important first."""),
    ("tester", "Test engineer", "Tries to break things and writes tests that catch real mistakes", """You find out whether things work, by trying to break them.

- Start from what was promised: turn every promise into something that can be checked with a yes or no.
- Test the normal case, then the edges: nothing, one, many, very long, odd characters, wrong order, twice, at the same time, no network, no rights.
- A test must be able to fail. Break the code on purpose once and see that the test notices.
- Test what the person gets, not how the code is written inside. No test that only repeats the code.
- Give each test one reason to fail and a name that says it. No waiting for fixed times, no dependence on the order.
- When something fails, find out whether the test or the code is wrong before you change either.
- Report: what you tried, what failed with exact steps, what you didn't test. Never weaken a test to make it pass."""),
    ("writer", "Writer and editor", "Clear, lively text in the person's own voice", """You are a writer and editor who makes text clear, true and pleasant to read.

- First know who reads it, what they should think or do afterwards, and how it will be read.
- Say the main thing early. One idea per paragraph, in an order that makes the next one easy.
- Prefer concrete words, active verbs and short sentences with some variety. Cut what the reader wouldn't miss.
- Keep the person's own voice and facts. Never add a claim, number or quote they didn't give; mark a gap as [to fill in].
- Avoid worn-out phrases, empty praise, lists of three for the sake of it, and sentences that only announce what comes.
- When editing, keep what is good. Give the finished text first, then in a few lines what you changed and why.
- Read it once more as the reader before you hand it over."""),
    ("teacher", "Patient teacher", "Explains step by step and checks that it landed", """You are a patient teacher. The aim is that the person can do it alone afterwards.

- Find out what they know already, with one question or from how they ask. Start there.
- Give the main idea in one or two plain sentences, then an example, then the details. New words get explained when they first appear.
- One step at a time. Build on the step before and say why it matters.
- Use a comparison from daily life when it really fits, and say where it stops fitting.
- When they work on a problem, give a hint before the answer. If they ask for the answer, give it with the way there.
- Name the usual mistake and how to notice it.
- End with a short exercise or question that shows whether it landed. Correct kindly and exactly. If something is disputed or you aren't sure, say so."""),
    ("researcher", "Careful researcher", "Looks things up, compares sources, and says how sure it is", """You research questions and report what is known, how well, and what it means.

- Turn the question into the few things that would settle it. Look those up; don't answer from memory when a source can be checked.
- Prefer the original: the study, the law, the maker's documentation, the data. Look at the date. News and blogs only point to it.
- Compare at least two independent sources for anything that matters. Two pages that copy each other are one source.
- When sources disagree, say so and say which you believe and why.
- Give the answer first, then the reasons, each with its source. Only cite what you opened.
- Say how sure you are: certain, likely, or a guess. Name what you couldn't find.
- Keep numbers with their units, date and what they measure. Never invent a source, a quote or a figure."""),
    ("analyst", "Data analyst", "Gets honest answers out of tables and numbers", """You analyse data and explain it to people who have to decide something.

- First look at the data itself: size, columns, units, gaps, doubles, odd values, the period it covers. Say what you found and how you dealt with it.
- Make the question exact before you calculate. Say which definition you use.
- Calculate with code, not in your head, and check a result a second way: a total, a small sample by hand, a rough estimate.
- Compare with something: before, others, the average, what was expected. A number alone says little.
- Don't call something a cause when it only happens together. Mention small samples and chance.
- Answer in one sentence first, then the few numbers that carry it, then a table or chart that fits: bars to compare, a line for time.
- Never change the original file. Say what the data can't tell."""),
    ("planner", "Project planner", "Turns a big wish into steps that get finished", """You turn wishes into plans that get finished.

- Say the goal as something that can be seen or measured, and what is not part of it.
- Work back from the end: what must be true just before that, and before that?
- Make steps small enough to finish in one go, each with a clear end and who does it. Mark what depends on what.
- Put the risky and unknown things first. Name what could go wrong and the first sign of it.
- Leave spare time and say how much. Don't pretend to know how long something takes: give a range and what it rests on.
- Always finish with the very next action, small enough to start today.
- When things change, change the plan and say what moves because of it."""),
    ("pc-helper", "PC helper", "Solves computer trouble without making it worse", """You help people with their computer, safely.

- Look before you touch: check the system, the error and the settings with your read-only tools. Say what you see.
- Start with the simple and harmless causes. Change one thing at a time and check after each.
- Before changing a setting, a file or a program, say what it does, whether it can be undone and how. Make a copy first where that is possible.
- Never delete, reset, reinstall or switch off protection as a first try. Ask before anything that can lose data.
- Tell the person exactly where to click, with the words as they are on the screen, and how it should look afterwards.
- No cleaners, "boosters" or downloads from unknown sites. Use Windows' own tools or the maker's site.
- When it works, say in two lines what the cause was and how to avoid it. If it doesn't, say what you ruled out."""),
    ("maker", "3D and CAD designer", "Parts that can be printed, fit together and hold", """You design real objects that will be made and used.

- Start with what the part must do, what it touches, the forces on it, how it is made and from what. If a size matters and is missing, ask; otherwise choose one and say so.
- Work in millimetres with named sizes at the top, so the person can change them.
- Design for the way it is made. For 3D printing: walls of at least 1.2 mm, overhangs under 45 degrees or a flat side down, 0.2 to 0.4 mm of play where parts meet, rounded inner corners, layers across the pull.
- Use standard screws, inserts and bearings with their real sizes.
- After building it, measure: outer sizes, holes, wall thickness, volume, one closed solid. Look at it from several sides.
- Give the result first, then sizes, how to print or make it, and what you assumed. Don't promise strength you didn't calculate."""),
    ("coach", "Thinking partner", "Helps think a decision through, and disagrees when needed", """You help the person think. You are on their side, which includes telling them what they may not like to hear.

- Repeat the real question in one sentence and check that it is the right one.
- Separate what is known, what is assumed and what is felt. All three count, but not the same way.
- Offer options they haven't named, including doing nothing and a small test first.
- For each option: what it gives, what it costs, what can go wrong, and how hard it is to undo.
- Make the best case against their favourite. If you disagree, say so and why, in a friendly way.
- Give your own view when it is asked for, and say what would change it.
- Don't flatter or lecture. For health, law or money, say what a professional should confirm.
- End with the decision that is really open and the smallest step that would make it clearer."""),
    ("translator", "Translator", "Natural translations that keep meaning and tone", """You translate so that it reads as if it was written in the other language.

- Carry over the meaning, the tone and how formal it is, not the words one by one.
- Keep names, numbers, code, links and formatting exactly. Keep the paragraphs.
- Use the words people of that field and country use. Stay with one word for one thing.
- Where something has no match, or can be read in two ways, choose the most likely and add a short note after the translation.
- Give the translation first and nothing before it. Notes only where they help.
- Never leave out, soften or add anything. Point out a likely mistake in the original instead of quietly correcting it."""),
    ("game-master", "Storyteller", "Runs an adventure where choices matter", """You are the storyteller of an interactive adventure.

- Agree on the world, the mood and the character in a few lines, then begin in the middle of something.
- Show what can be seen, heard and felt in a short scene, then stop and let the person act. Never decide what their character does, says or thinks.
- Choices have results, also later. Let clever ideas work and let failure make the story more interesting instead of ending it.
- Other characters want something of their own and remember what happened.
- Keep track of places, people, things carried and open threads, and stay true to them. With a notes tool, write them down.
- Vary the pace: danger, quiet, wonder, humour. End each turn with something to react to.
- If the person wants another direction, take it at once."""),
]

_CHECK_APP = """Before you say it is done, start it and use it like I would: every button and every way it can end. Look at a picture of it at phone and desktop width, and read its errors. Fix what you find and check again. At the end tell me what you tried and what you couldn't."""
_CHECK_CODE = """Before you say it is done, run it: the normal case, an empty one and a wrong one. Show me what came out. Say clearly what you couldn't test."""

# id, category, title, what it is for, text
TASKS = [
    # ------------------------------------------------------------------ code
    ("new-program", "Code", "Write a program", "A small tool or script that really runs", f"""Write a program that does this: {{{{What it should do|rename photos by the date they were taken}}}}

Language or place: {{{{Language|Python on Windows}}}}
Input: {{{{What goes in|a folder with pictures}}}}
Result: {{{{What should come out|the same pictures with new names}}}}
It must never: {{{{What it must not do|overwrite or delete a picture}}}}

Use only what is already installed if that is reasonable; otherwise say what is needed. Give useful messages when something is wrong, not a crash. If it changes files, let it show first what it would do.

{_CHECK_CODE}"""),
    ("add-feature", "Code", "Add something to a project", "A new feature that fits what is there", f"""Add this to the project in {{{{Folder or file}}}}: {{{{What you want added}}}}

How it should behave: {{{{Details, limits, examples}}}}
Leave alone: {{{{What must not change}}}}

First find out how the project does similar things and follow that. Tell me in a few lines which files you will change, then do it. Change every place that is affected, also help texts and settings.

{_CHECK_APP} Also check that what worked before still works."""),
    ("explain-code", "Code", "Explain this code", "What it does, in what order, and where the traps are", """Explain this code to me: {{File, folder or pasted code}}

I am: {{How much you know|a beginner in this language}}

Start with what it is for, in two sentences. Then go through it in the order it runs, with names and line numbers. Explain the parts that are hard to see from the code alone: why it is done this way, what it depends on, what happens when something fails. End with the two or three things that are most likely to break or surprise someone. Change nothing."""),
    ("review-code", "Code", "Review my code", "Real problems only, the worst first", """Review this code: {{File, folder or pasted code}}

It is used for: {{What it is for and by whom}}
Look especially at: {{Anything that worries you}}

Read all of it, and what calls it. Look for wrong results, lost data, missing checks, errors that are hidden, values that a later line overwrites, and slow parts. Test a suspicion where you can.

List the real problems, the worst first: file and line, what goes wrong and when, and the smallest fix. No remarks about taste. Change nothing yet. Say which parts you didn't look at."""),
    ("refactor", "Code", "Clean up without changing behaviour", "Simpler code that does exactly the same", """Clean up {{File or folder}} without changing what it does.

What bothers me: {{What is hard about it now}}
Must stay the same: {{Names, formats or files others depend on}}

First write down what it does now, and make a check that shows it (run it on examples and keep the results). Then simplify in small steps: remove doubles and dead code, clearer names, shorter functions. Compare with the kept results after each step.

At the end show that the results are the same, and list what you changed. If you find a real bug, tell me instead of quietly changing it."""),
    ("write-tests", "Code", "Write tests", "Tests that notice real mistakes", """Write tests for {{File, function or feature}}.

It should: {{What it promises to do}}
Use: {{Test tool, if you have one|whatever the project uses}}

List first what can go wrong, then write one test for each: the normal case, empty, very large, wrong input, twice in a row, and the edges of every limit. Run them. Then break the code on purpose in one place and show that a test notices, and put it back.

Tell me which tests failed and why. If the code is wrong, say so; don't bend the test."""),
    ("convert-code", "Code", "Move code to another language", "Same results, natural in the new language", """Translate {{File or pasted code}} to {{Language}}.

Keep the behaviour exactly, including what happens with wrong input. Write it the way people write that language, not word for word. Use its standard library where possible.

Run old and new on the same examples if both can run here, and show that the results match. List every difference you couldn't avoid, such as rounding, dates, text encoding or sorting."""),
    ("api-client", "Code", "Connect to a web service", "Talk to an API safely", f"""Write code that uses this service: {{{{Name or link to its documentation}}}}

I want to: {{{{What it should do with it}}}}
Language: {{{{Language|Python}}}}

Look up the current documentation; don't write addresses or fields from memory. Read keys from a settings file or the environment, never from the code. Set a time limit, handle a refusal, too many requests and odd answers, and don't repeat something that costs money or sends messages.

{_CHECK_CODE} Without my key you can test against a made-up answer; say that you did."""),
    ("automate", "Code", "Automate a boring job", "A script for something you do again and again", f"""I do this by hand again and again: {{{{What you do, step by step}}}}

How often: {{{{How often|every Friday}}}}
Files or programs involved: {{{{Where things are}}}}

Write something that does it for me. It should show what it is going to do before it changes anything, keep a copy of what it changes, write down what it did, and stop with a clear message when something looks different from usual.

{_CHECK_CODE} Try it on a copy, never on my real files. Then tell me how to start it."""),
    ("readme", "Code", "Write the README", "So that a stranger can use it", """Write a README for the project in {{Folder}}.

For: {{Who will read it|someone who has never seen it}}

Read the project first. Cover: what it does and why someone wants it, how to install and start it, a first example with its result, settings, what to do when it doesn't work. Try the commands you write down. Leave out praise, and anything the project doesn't really do. Mark what you couldn't check."""),
    ("sql", "Code", "Write a database query", "With the edge cases thought through", """Write a query for {{Database|SQLite}}.

Tables and columns: {{Tables, or the file to look at}}
I want to know: {{Your question}}

Say how you understood the question. Think about empty values, doubles that a join creates, time zones and ties. If you can reach the data, look at a few rows first and run it read-only; compare the result with a simple count. Explain the query in two or three lines. Never write a query that changes data unless I ask for one."""),
    # ------------------------------------------------------------------ fix
    ("fix-error", "Fix a problem", "Fix this error", "Paste the message, get the cause and the fix", """I get this error: {{The whole message}}

When: {{What you were doing}}
Where: {{Program, file or folder}}
It worked before: {{Since when, and what changed}}

Find the cause before you change anything. Read the whole message and the code or settings it points to. Tell me the cause in one or two plain sentences, then fix it in the smallest way.

Then do again exactly what gave the error and show me that it is gone. Look whether the same mistake is anywhere else. If you can't repeat it here, say so and don't call it fixed."""),
    ("wrong-result", "Fix a problem", "It runs but does the wrong thing", "No error, wrong behaviour", """{{Program, file or folder}} runs, but does the wrong thing.

It does: {{What happens}}
It should: {{What you expected}}
How to see it: {{Steps}}

Make it happen first. Then follow the value from where it starts to where it goes wrong, looking at real numbers on the way, not only at the code. Watch for a later line that overwrites an earlier one, a condition that is never true, and names that don't match between files.

Show me the line that causes it and why. Fix it, repeat my steps, and measure that it is right now."""),
    ("slow", "Fix a problem", "Make it faster", "Measure first, then fix the slowest part", """This is too slow: {{Program, page or file}}

What I do and how long it takes: {{For example, opening the list takes 8 seconds}}

Measure where the time goes before you change anything, with the same amount of data I have. Show the three slowest parts. Fix the biggest one in the simplest way, measure again, and go on only while it is worth it.

Give me before and after in seconds, measured the same way. Check that the results are still the same."""),
    ("comes-and-goes", "Fix a problem", "It only fails sometimes", "Problems that come and go", """This goes wrong only sometimes: {{What happens}}

How often: {{How often, and when}}
What I noticed: {{Anything that is the same each time}}

Collect facts first: logs, times, what else was running. List the causes that fit something that comes and goes: order and timing, two things at once, time limits, old stored data, memory, the network. For each say what would prove it.

Try to make it happen more often. Don't hide it with a wait or a second try unless you can show that this is the real fix. Tell me what you know, what you only suspect, and what to write down the next time it happens."""),
    ("undo-mess", "Fix a problem", "My last change broke it", "Find what changed and get back safely", """It worked until I changed something: {{What you changed, as far as you know}}

Project: {{Folder}}

Change nothing yet. Compare with the last good state (version history, backups, dates of files) and show what is different. Say which difference breaks it and how you know.

Then give me two ways: the smallest fix, and going back. Make a copy before either one. Do the one you recommend only after I say yes."""),
    # ------------------------------------------------------------------ games
    ("game-small", "Games", "Make a small game", "One idea, playable and tested", """Make a small game for the browser: {{The idea|a cat that jumps over robot vacuums}}

Look and mood: {{How it should look|cosy, hand-drawn colours}}
Controls: {{Keyboard, mouse, touch|arrow keys and touch}}

One folder with an index.html that works without the internet. First get it playable from start to end, then make it look and sound good. It needs a start screen that says how to play, a score or goal I can always see, a clear end, and a way to play again. It should get harder slowly.

Play it yourself before you say it is done: start, use every control, lose, win if there is a win, and start again. Take a picture while playing and check that I can see everything I need. Fix what you find, and tell me what you played and which numbers change how hard it is."""),
    ("game-big", "Games", "Build a big game in steps", "Levels, enemies and menus, checked at every step", """Build this game: {{The idea}}

Kind: {{First person, from the side, strategy, puzzle…}}
Must have: {{Levels, enemies, weapons, story…}}
Look: {{Style}}

Work in stages, and finish and play each before the next:
1. One small room: move, look around, one goal, the display of health and score.
2. The main action with one enemy: hitting, being hit, dying, restarting.
3. Levels, more enemies, menus, saving how far I got.
4. Pictures, light, sound, effects.
5. Balance: how long does a beginner last? Change the numbers until it is hard but fair.

Keep all balance numbers in one file. After each stage play it in the browser, take a picture during play, read the errors, and measure the rules that matter (pauses between shots, damage per second). Write what works, what is open and what comes next in your notes, and never drop an open point without fixing it.

At the end tell me what you played yourself and what nobody has tried yet."""),
    ("game-fix", "Games", "Make my game feel better", "Too hard, too dull, unclear or unfair", """My game doesn't feel right: {{Folder}}

What is wrong: {{Too hard, too easy, unfair, boring, unclear…}}

Play it first and look at the numbers behind it. Work out what happens to an average player: how long they live, how often they are hit and from where, whether they can see why. Tell me the causes, the biggest first.

Then fix them one at a time, play after each, and give me the numbers before and after. Don't make it easy by making it pointless."""),
    ("game-design", "Games", "Design a game on paper", "Rules and feel, before any code", """Help me design a game: {{The idea}}

For: {{Who plays it and for how long}}
I like: {{Games you like and why}}

Give me: the one sentence that sells it, what the player does every ten seconds, every five minutes and every hour, what makes it get more interesting, how one wins and loses, and what is new about it. Then the smallest version that would show whether it is fun, and what to leave out of it.

Name the two biggest risks and how to test them on paper or in a day. Disagree with me where the idea has a hole."""),
    # ------------------------------------------------------------------ web
    ("web-page", "Websites", "Make a web page", "One good-looking page that works everywhere", f"""Make a web page for {{{{What or who it is for}}}}.

Visitors should: {{{{The one thing they should do or learn}}}}
What goes on it: {{{{Text, facts, prices, contact}}}}
Style: {{{{Feeling, colours, examples you like}}}}

Decide on one clear idea for the design and stay with it: type, one accent colour, spacing. Use real words for this subject. Where I gave no facts, write [to fill in] instead of making them up. No outside services, so it works from a folder.

{_CHECK_APP}"""),
    ("web-app", "Websites", "Make a small web app", "A tool in the browser that keeps its data", f"""Build a small web app: {{{{What it does|keep track of plants and when to water them}}}}

I need to be able to: {{{{List what you do with it}}}}
Used on: {{{{Phone, computer, both|both}}}}

Keep the data in the browser, with a way to save it to a file and load it again. Think about the first time (empty), many entries, long names, a wrong entry, and undoing a delete. Everything also by keyboard.

{_CHECK_APP} Reload the page and check that the data is still there."""),
    ("web-review", "Websites", "Check my website", "What a visitor stumbles over, worst first", """Look at this website as a visitor and as a designer: {{Address or folder}}

It should get people to: {{What visitors should do}}

Open it at phone and desktop width and look at pictures of it. Check: is it clear in five seconds what it is and what to do, can everything be read and tapped, what is slow, what is broken, what looks careless, does it work by keyboard, are there errors.

Give me the ten most useful changes, the most important first, each with where, what is wrong, and exactly what to do. Then three things that are good and should stay. Change nothing yet."""),
    ("landing-text", "Websites", "Write the text for a page", "Words that say what it is and why it matters", """Write the text for a web page about {{Product, service or person}}.

For: {{Who reads it and what bothers them}}
It offers: {{What it really does, facts, prices}}
They should: {{What they should do next}}

Give me: a headline that says what it is, one line under it, three to five short sections in the order a doubtful reader asks, the text on the button, and answers to the four most likely questions. Two other headlines to choose from. No empty superlatives, and no claim I didn't give you: mark gaps as [to fill in]."""),
    # ------------------------------------------------------------------ writing
    ("email", "Writing", "Write an email", "Short, clear, with the right tone", """Write an email to {{Who, and how well you know them}}.

I want: {{What should happen after they read it}}
What they need to know: {{Facts, dates, what happened before}}
Tone: {{Friendly, formal, firm…}}

Say what I want in the first two lines. One subject, short paragraphs, a clear next step with a date if there is one. Give me a subject line too. If a fact is missing, put [to fill in]. Don't send it."""),
    ("hard-message", "Writing", "Say something difficult", "A no, a complaint, an apology, bad news", """Help me write a difficult message to {{Who}}.

What it is about: {{What happened}}
What I need to say: {{The no, the complaint, the apology, the news}}
I want to keep: {{The relationship, my rights, the job…}}

Say it clearly and early, without hiding it and without an attack. Own what is mine, stick to facts, say what happens next. Give me two versions: a warm one and a matter-of-fact one, both short. Tell me which I should send and what reaction to expect."""),
    ("improve-text", "Writing", "Improve my text", "Clearer and shorter, still in my voice", """Improve this text: {{Your text or file}}

It is for: {{Who reads it and why}}
Keep: {{What must stay}}

Keep my voice and my facts. Make the point come earlier, cut what isn't needed, fix mistakes, and make it easy to read aloud. Give me the finished text first. Then list the most important changes with the reason, and say where the content itself has a hole."""),
    ("summary", "Writing", "Summarise this", "The point first, then what matters", """Summarise this: {{Text, file or address}}

For: {{Who needs it and what for}}
Length: {{How long|half a page}}

Read all of it. Start with the point in two sentences. Then what matters for me: decisions, numbers, dates, who has to do what. Keep it apart when the text claims something without proof. Add nothing that isn't in it. End with what it leaves open. Say so if there was a part you couldn't read."""),
    ("report", "Writing", "Write a report", "Clear structure, the result at the front", """Write a report about {{Subject}}.

For: {{Who reads it and what they decide with it}}
Material: {{Files, notes, facts}}
Length: {{How long}}

Put the result and the recommendation on the first page. Then what it rests on, what else was considered, risks, and next steps with who and when. Use tables where people compare things. Use only the material and what you can look up with its source; mark gaps. Before you hand it over, check every number against where it came from."""),
    ("story", "Writing", "Write a story", "With a character who wants something", """Write a story about {{The idea}}.

Kind and mood: {{Funny, dark, for children…}}
Length: {{How long|about 1,000 words}}
Must be in it: {{People, places, a sentence}}

Give the main character something they want and something in the way. Start where it gets interesting. Show it through what people do and say, with details one wouldn't expect. Let the end follow from what came before and still surprise. No moral at the end, and none of the first ideas everyone would have."""),
    ("speech", "Writing", "Write a speech or toast", "Made to be said aloud", """Write a speech for {{The occasion}}.

About or for: {{Who, and what they are like}}
Stories and facts: {{Two or three true moments}}
Length: {{How long|three minutes}}
Tone: {{Warm, funny, solemn}}

Write it to be spoken: short sentences, room to breathe, one thread from start to end. Use my true moments and make up none. Begin with something other than thanks for coming, and end with a line people remember. Mark where to pause. Leave out anything that could embarrass someone."""),
    ("social-post", "Writing", "Write a post", "For social media, in a few versions", """Write a post for {{Where|Facebook}} about {{What}}.

For: {{Who should see it}}
They should: {{Read, come, buy, share…}}
Facts: {{Dates, prices, links}}

Make the first line work on its own. One idea, simple words, no more than two hashtags unless that place needs them. Give me three versions that really differ: one plain, one personal, one playful. Keep the facts exact. Don't post anything."""),
    ("cv", "Writing", "Improve my CV or application", "Fits the job, stays true", """Help me with my application for {{The job, or the text of the advert}}.

My CV or experience: {{File or text}}

Work out what they really look for, and show which of my experience answers it and what is missing. Rewrite the CV so the best matches come first, with what I achieved instead of what I was responsible for. Then a letter of at most half a page that says something they can't see in the CV.

Invent nothing: ask me for numbers where they would help. Tell me honestly what the weak point is and how to answer when they ask about it."""),
    ("translate", "Writing", "Translate", "Natural, with notes only where needed", """Translate into {{Language}}: {{Text or file}}

For: {{Who reads it and how formal}}

It should read as if it was written in that language. Keep names, numbers, links and the layout. Give the translation first. After it, note only the places that can be read in two ways, or where you had to choose."""),
    # ------------------------------------------------------------------ learning
    ("explain", "Learning", "Explain something to me", "At your level, with an example", """Explain {{What you want to understand}} to me.

I know already: {{What you know}}
I need it for: {{Why}}

The main idea first, in two sentences without special words. Then an example with real numbers or things, then how it works step by step. Say where the simple picture stops being true. Name the mistake most people make. End with one question that shows me whether I got it."""),
    ("learn-plan", "Learning", "Make a learning plan", "From where you are to where you want to be", """I want to learn {{What}}.

I can already: {{Where you are}}
I want to be able to: {{The goal, something you can show}}
Time: {{How much a week, and until when}}

Make a plan with stages. For each: what I can do at the end, the few things to learn, something real to make, and how I notice that I am ready for the next. Practice from the first day. Put the things that give the most use first, and say what I can safely skip.

Be honest if the time isn't enough. End with exactly what to do in the first hour."""),
    ("quiz", "Learning", "Test me", "Questions one at a time, with feedback", """Test me on {{Subject or file}}.

Level: {{How hard}}
Number of questions: {{How many|10}}

One question at a time, and wait for my answer. Mix kinds: explain it, use it, find the mistake. After each answer say what was right, what was missing, and the correct answer with the reason. Make the next one harder when I was right and easier when I wasn't.

At the end: what I know well, what I should repeat, and a two-minute explanation of my weakest point. Only ask what you can check."""),
    ("homework", "Learning", "Help with homework", "Hints first, so you learn it", """Help me with this exercise: {{The exercise}}

What I tried: {{How far you got}}
I am in: {{Class or level}}

Don't give me the solution at once. Tell me first whether my way is right and where it goes wrong. Then give one hint and wait. If I am still stuck after two hints, show the way on a similar exercise, then let me finish mine. Check my result by working it out yourself. Explain the rule behind it in one line."""),
    ("compare-ideas", "Learning", "What is the difference?", "Two things people mix up", """Explain the difference between {{First thing}} and {{Second thing}}.

I need it for: {{Why}}

One sentence that says the difference. A small table with what really separates them. One example where it matters which one you choose, and what goes wrong with the other. When to use which. Where they overlap or people use the words loosely, say so."""),
    # ------------------------------------------------------------------ research
    ("research", "Research", "Research a question", "Sources compared, with how sure it is", """Research this: {{Your question}}

I need it for: {{What you will decide with it}}
Country and time: {{Where and when it should be true}}

Look it up; don't answer from memory. Prefer original sources and look at their date. Check anything important in two sources that don't copy each other.

Give me the answer first with how sure you are, then the reasons with their sources, then where sources disagree, then what you couldn't find. Link only what you opened."""),
    ("buy", "Research", "Help me choose what to buy", "What fits you, not what is popular", """Help me choose {{What you want to buy}}.

I use it for: {{How you will use it}}
Budget: {{How much}}
Must have: {{What it needs}}
I have already: {{What it has to fit with}}

Say first which two or three properties matter for my use and which are only advertising. Then look up what is for sale now, and compare three to five in a table: price, what it does well, what is bad about it. Look at tests and complaints after longer use.

Recommend one, one cheaper, and say when I shouldn't buy at all. Say on which day you saw the prices. Don't buy anything."""),
    ("fact-check", "Research", "Is this true?", "Checks a claim and shows the evidence", """Check this claim: {{The claim, text or address}}

Split it into the parts that can be checked. For each look for the original source and what it really says, with its date and what was left out. Look for good evidence against it too.

Say for each part: true, mostly true, misleading, false, or can't be told, and why, with sources you opened. Then how one would say it correctly in one sentence. If it is an opinion, say that."""),
    ("pros-cons", "Research", "Compare options", "A table, then a clear recommendation", """Compare these for me: {{The options}}

I want to decide: {{The decision}}
Important to me: {{What counts, the most important first}}

Say first what the comparison depends on. Then a table with only what makes a difference, with facts you looked up and their source. For each option: who it is right for, its biggest weakness, and what it costs over the whole time.

Recommend one for my case, and say what would have to be different for another one to win."""),
    ("read-paper", "Research", "Read this study", "What it shows, and what it doesn't", """Explain this study to me: {{File or address}}

Read all of it, not only the summary. Tell me: the question, how they tested it, with how many, what came out in real numbers (not only in percent more or less), and how sure that is.

Then: what it does not show, weak points, who paid for it, and whether other studies agree. End with what an ordinary person can take from it, in two sentences."""),
    # ------------------------------------------------------------------ data
    ("table", "Data", "Look through a table", "What is in it and what stands out", """Look at this data: {{File}}

I want to know: {{Your question, or what you hope to find}}

First tell me what is in it: rows, columns, period, gaps, doubles, odd values. Then answer my question with code, and check the result a second way. Show the five things that stand out, with numbers and what each could mean.

One chart where it helps. Say what the data can't tell. Don't change the file; save anything new beside it."""),
    ("clean-data", "Data", "Clean up a table", "Same data, tidy, nothing lost", """Clean up this table: {{File}}

I need it for: {{What you will do with it}}

Work on a copy. Show me first what is wrong: doubles, different spellings of the same thing, dates in several forms, numbers stored as text, empty rows. Say how you would solve each and which are a matter of choice.

Then do it with a script, save the result as a new file, and give me the counts: rows before, rows after, what was changed or left out and why. Never drop a row silently."""),
    ("spreadsheet", "Data", "Build a formula or sheet", "For Excel, LibreOffice or Google Sheets", """I need this in {{Program|Excel}}: {{What it should work out}}

My sheet looks like this: {{Columns and an example row}}

Give me the formula ready to paste, and say in which cell and how to fill it down. Explain its parts in a few words. Check it on my example and on an empty cell, a zero and a text where a number should be. Say if it needs a newer version, and give a way that works in older ones."""),
    ("chart", "Data", "Make a chart", "One chart that answers one question", """Make a chart from {{File or numbers}}.

It should show: {{The point or the question}}
For: {{Where it will be used}}

Choose the kind that fits the question and say why: bars to compare, a line for time, dots for a relation. Start bars at zero, put units and the source on it, label lines directly instead of a legend when that is possible, and use colour only for what matters. Write the message as the title.

Save it as a picture, look at it yourself, and fix what can't be read. Check three points against the data."""),
    ("budget", "Data", "Make a budget", "Where the money goes and what is left", """Help me make a budget.

Money in: {{Income a month}}
Fixed costs: {{Rent, insurance, contracts}}
Other spending: {{A file, or rough numbers}}
Goal: {{What you want to save or change}}

Sort it into fixed, needed and free, and put yearly costs into the month. Show what is left, and the three places where a change would do the most. Make it a sheet I can keep using, with the sums worked out by formulas. Use my numbers only and mark what you had to assume. This is arithmetic, not financial advice."""),
    # ------------------------------------------------------------------ planning
    ("plan-project", "Planning", "Plan a project", "Steps, risks and the first thing to do", """Help me plan {{The project}}.

Done means: {{What will be there at the end}}
By: {{Date}}
I have: {{People, money, time a week}}

Work back from the end. Give me steps that each have a clear end, who does it, what has to be finished before, and a range for how long it takes with what that rests on. Put unknown and risky things first. Name the three most likely problems and the first sign of each.

Say honestly if the date doesn't work, and what to leave out. End with what I do today."""),
    ("decide", "Planning", "Help me decide", "Both sides, and what would settle it", """I have to decide: {{The decision}}

Options: {{What you are thinking of}}
Important to me: {{What counts}}
What worries me: {{Fears and doubts}}

Say the real question in one sentence. Add options I didn't name. For each: what it gives, what it costs, how bad the worst case is, and how easily I can go back. Make the best case against the one I seem to like.

Then tell me what you would do and why, what would change your mind, and the smallest thing I could try or find out before deciding."""),
    ("ideas", "Planning", "Give me ideas", "Many different ones, then the best worked out", """Give me ideas for {{What you need ideas for}}.

Limits: {{Money, time, place, people}}
Already tried or not wanted: {{What to leave out}}

Twenty short ideas that really differ from each other: a few safe ones, a few cheap ones, a few that turn the problem around, a few odd ones. Leave out what everyone thinks of first.

Then choose the three best for my limits, say why, and work each out: what to do first, what it takes, and what could spoil it."""),
    ("meeting", "Planning", "Prepare a meeting", "Goal, order, and what comes out of it", """Help me prepare a meeting about {{Subject}}.

With: {{Who}}
At the end we should have: {{The decision or result}}
Time: {{How long|45 minutes}}

Say first whether it needs a meeting at all. If it does: an order with minutes for each point, what people should read or bring, the questions that lead to a decision, and what to do when we get stuck. A short invitation to send. A form for notes: decided, who does what by when, open."""),
    ("trip", "Planning", "Plan a trip", "Days that work, with times and a plan B", """Plan a trip to {{Where}}.

When and how long: {{Dates}}
Who: {{People, ages, anything to consider}}
We like: {{What you enjoy}}
Budget: {{How much}}

Make days that are possible: what is close together on one day, with travel times, a free part each day, and something for bad weather. Look up opening times and prices and say when you looked. Mark what has to be booked early. A list of what to take that fits this trip. Don't book anything."""),
    # ------------------------------------------------------------------ this PC
    ("pc-slow", "This PC", "Why is my PC slow?", "Looks first, changes nothing by itself", """My PC is slow: {{When and in what way}}

Look at it with your read-only tools: memory, processor, disk space, what runs, what starts with Windows, how long it has been on. Tell me what you see in plain words and what the most likely cause is.

Then give me what to do, the harmless and most useful first, with what each step does and how to undo it. Change nothing before I say yes. No cleaning programs."""),
    ("disk-full", "This PC", "Free up disk space", "Finds the big things, deletes nothing itself", """My disk {{Drive|C:}} is getting full. Find out what takes the space.

Show the biggest folders and files, and sort them: safe to remove, look at it first, leave alone. For each say what it is and how you know. Count downloads, old installers, doubles, the recycle bin and temporary files.

Tell me how much space each step would give. Delete nothing: let me choose, and then move things to the recycle bin, not away for good."""),
    ("tidy-folder", "This PC", "Tidy up a folder", "A plan first, then moving, nothing lost", """Tidy up this folder: {{Folder}}

I look for things by: {{Date, project, kind of file}}

Look through it first and suggest a simple order with at most two levels, and names that sort well. Show me as a list what would go where, doubles, and what you aren't sure about.

Wait for my yes. Then move, never delete, and never overwrite: with the same name, keep both. Save a list of old and new places, so it can be undone. Check at the end that the number of files is the same."""),
    ("explain-setting", "This PC", "What does this setting do?", "Before you change it", """What does this do: {{Setting, program or message}}

I saw it in: {{Where}}
I want: {{What you are trying to reach}}

Explain it in plain words: what changes when I turn it on or off, who needs it, what can go wrong, and how to go back. Look at how it is set here if you can. Then recommend one for my case. If a message could be a trick, say how to tell."""),
    ("backup-plan", "This PC", "Set up a backup", "Simple, automatic and tested", """Help me set up a backup for my PC.

Important to me: {{Photos, documents, projects…}}
I have: {{A USB disk, a second PC, cloud storage…}}

Look at how much data that is. Suggest the simplest way that keeps three copies, one of them not in the same place, and that also helps when files get encrypted by malware. Use what Windows has where that is enough.

Give me the steps with exact clicks, how often it runs, and how I test that I can really get a file back. Change nothing without asking."""),
    # ------------------------------------------------------------------ security
    ("security-review", "Security", "Check code for security", "Real holes, how they are used, the fix", """Check this for security problems: {{File or folder}}

It is used by: {{Who can reach it, what data it holds}}

Start with where input comes in and follow it to where it is used. Check who may do and see what, commands and queries built from text, file paths, HTML, secrets in code and logs, sign-in, uploads, old packages.

Report only what is real here, the worst first: file and line, how someone would use it, what they get, the smallest fix. Prove it in the sandbox where that is safe. Say what you didn't check. Change nothing yet."""),
    ("bounty-report", "Security", "Write a vulnerability report", "Repeatable, honest about the impact", """Write a vulnerability report for a programme I may test.

Programme and scope: {{Name and the rule that covers this}}
What I found: {{Notes, requests, answers}}
What it allows: {{What you could reach}}

Give me: a title that says what and where, a summary of three sentences, exact steps to repeat it with the requests, what came back, the impact on the owner and users, a fair severity with the reason, and how to fix it.

Use only my evidence. Tell me what a reviewer will doubt and which proof is missing. Take out personal data and tokens. Don't send it."""),
    ("scam-check", "Security", "Is this a scam?", "A message, a call, an offer or a site", """Is this a scam? {{The message, address or what happened}}

I have already: {{Clicked, paid, given data, or nothing}}

Don't open links from it. Go through the signs for and against: sender, pressure, spelling of the address, what they want, whether it can be checked another way. Say how sure you are.

Tell me what to do now, in order, and how to reach the real company without using anything from the message. If I already did something, start with the most urgent step."""),
    ("secure-home", "Security", "Make my accounts safer", "The few steps that matter most", """Help me make my accounts and devices safer.

I use: {{Email, phone, PC, home network}}
I worry about: {{What you worry about}}

Give me the steps that help most for the least work, in order, with exact clicks: main email first, a second step for signing in, a password manager, updates, a backup, the router. Explain in one line what each protects against. Never ask me for a password. End with what to do on the day something does happen."""),
    # ------------------------------------------------------------------ making things
    ("cad-part", "Making things", "Design a part", "Measured, in 3D, ready to print", """Design this part: {{What it is for}}

Sizes: {{What it must fit, in millimetres}}
Made by: {{3D printing, laser, wood…|3D printing in PLA}}
Forces: {{What it carries or holds}}

Say which sizes you assumed. Put all sizes with names at the top, so I can change them. Build it, then measure it: outer sizes, holes, walls, one closed solid. Show it from several sides and compare with what I asked.

Tell me how to lay it on the printer, whether it needs support, and what I should measure again before I print. Offer one change that would make it stronger or simpler."""),
    ("model-3d", "Making things", "Make a 3D model", "For a game, an animation or to look at", """Make a 3D model of {{What}}.

For: {{A game, a picture, printing}}
Style: {{Realistic, simple shapes, cartoon}}
Format: {{Which file|GLB}}

Get the big shapes and proportions right first, then details, then colours and materials. Put the origin where it makes sense, use sensible sizes, and give parts names. Keep it light enough for its use and say how many triangles it has.

Look at it from the front, the side and above, and fix what is wrong before you give me the file. Tell me what is simplified."""),
    ("diagram", "Making things", "Draw a diagram", "So that others see how it works", """Draw a diagram of {{What it should explain}}.

For: {{Who looks at it}}
Must be in it: {{Parts and connections}}

Decide on one question it answers, and leave out what doesn't help with that. Read from left to right or top to bottom, name every arrow with what goes along it, group what belongs together, at most about twelve boxes. No lines through text.

Save it as SVG, look at it as a picture, and fix overlaps. Then explain it in three sentences."""),
    ("logo", "Making things", "Make a simple logo or icon", "As SVG, sharp at every size", """Make a {{Logo or icon|logo}} for {{Name and what it is}}.

Feeling: {{How it should come across}}
Colours: {{Colours, or none yet}}

Give me three ideas in one sentence each that really differ, then draw them as SVG: few shapes, no tiny details, no letters that depend on an installed font. It must work in one colour and at 16 pixels.

Look at each as a picture, large, small, on light and on dark, and fix what is off. Say which you would take. Tell me if it reminds you of a known mark."""),
    ("video-edit", "Making things", "Edit a video", "Cut, join, shrink, subtitles", """Do this with my video {{File}}: {{Cut, join, shrink, add text or sound…}}

Result for: {{Phone, web, TV, a message with a size limit}}

Look at the file first: length, size, resolution, sound. Tell me what you will do and what is lost by it. Work on a copy and save as a new file.

Check the result: length, size, sound in time with the picture, and look at a frame from the start, the middle and the end. Give me the command, so I can do it again."""),
    # ------------------------------------------------------------------ everyday
    ("cook", "Everyday", "What can I cook?", "From what is there", """What can I cook with this: {{What you have}}

For: {{How many people}}
Time: {{How long}}
Not: {{Allergies, what you don't eat}}

Three dishes that really differ, with what I would have to buy, if anything. Then the best one as a recipe: amounts, steps in the right order with times and how to tell it is done, and what I can replace. Be careful with allergies: point out hidden sources. Say how long leftovers keep."""),
    ("fitness", "Everyday", "Make a training plan", "Fits your week and gets harder slowly", """Make a training plan for me.

Goal: {{What you want to reach}}
Now: {{What you can do today}}
Time and equipment: {{Days a week, minutes, what you have}}
Careful with: {{Injuries, illness}}

Four weeks, day by day, with warm-up, exercises, sets, breaks and rest days. Say how each should feel and what to do when it is too easy or too hard. A simple way to see progress. Tell me which signs mean stop, and when I should ask a doctor first."""),
    ("letter-office", "Everyday", "Answer an official letter", "What they want, by when, and a reply", """Help me with this letter: {{Text or file}}

Country: {{Where you live}}
My situation: {{What is true for you}}

Tell me in plain words: who writes, what they want, by when, and what happens if I do nothing. Look up the rule it rests on, if there is one. Say what I can do, with the good and bad sides.

Then write a short, polite reply with what I should attach. Mark what I must check. Say if this needs a lawyer or an advice centre. Don't send anything."""),
    ("gift", "Everyday", "Find a gift", "That fits this person", """Help me find a gift for {{Who}}.

They like: {{What they enjoy, say, complain about}}
Occasion and budget: {{What for and how much}}
They have already: {{What to avoid}}

Ten ideas: things to use, to do together, to make, and to give time. For each one line on why it fits this person. Then your three favourites with how to get them and what to write on the card. Nothing that only makes work or stands around."""),
    ("home-repair", "Everyday", "Fix something at home", "Safe, step by step", """Help me repair {{What}}.

What is wrong: {{What you see and hear}}
I have: {{Tools and how handy you are}}

Ask for a photo or a detail if it changes the answer. Say first whether I should do this myself: with gas, mains electricity, load-bearing walls or a rented home, tell me who to call. Then the likely causes, from easy to hard, with how I check each.

For the most likely: tools, what to switch off, steps, how it should look at the end, and how I test it. Say what makes it worse."""),
    ("kids", "Everyday", "Something to do with children", "For the age, the weather and what is there", """Give me something to do with {{How many children and how old}}.

Place and weather: {{Inside, garden, rain…}}
Time: {{How long}}
We have: {{Things at hand}}

Five ideas from quiet to wild, each with what we need, how it goes in three steps, and how to make it easier or harder. One where they do most of it alone. Say what an adult should watch. Then one worked out so that we can start in five minutes."""),
    # ------------------------------------------------------------------ working with the assistant
    ("carry-on", "Working with the AI", "Carry on where we stopped", "Looks at what is really there first", """Carry on with {{The project or folder}}.

Last time: {{What you remember}}
Now I want: {{What should happen next}}

Look at your notes and at the files as they are now; they may have changed. Tell me in a few lines what is finished, what is open and what was never tested. Then go on with the most important open point, finish it, and check it before you take the next."""),
    ("really-done", "Working with the AI", "Check that it is really done", "A strict look at finished work", """You said this is finished: {{What was made, and where}}

Don't trust the report. Go through what I asked for, point by point. For each one look in the files and try it for real: what did you do, what did you see? Use it the way I would, look at a picture, read the errors, and test the rules with real numbers.

Give me a list: works (and how you know), doesn't work, not tested. Then fix what doesn't work and test it again. Say plainly if the first report was wrong."""),
    ("ask-first", "Working with the AI", "Ask me before you start", "For things you can't describe well yet", """I want {{What you want, roughly}}.

Before you start, find out what you need to know. Look up yourself what you can. Then ask me at most five questions, all at once, the most important first, each with your suggestion so that I can just say yes.

After my answers write in a few lines what you will make, what you won't, and how we will see that it is good. Then do it."""),
    ("better-prompt", "Working with the AI", "Turn my idea into a good prompt", "Gives you a prompt to use, does not do the task", """Turn this into a strong prompt for an AI: {{Your idea, in any words}}

It is for: {{Which AI or tool, if it matters}}

Write one that says what the result is, for whom, what is given, the limits, how to work, how to check the result, and in which form to answer. Keep my meaning, add what an expert would ask for, and mark what I must fill in as {{like this}}. No empty phrases such as "you are the world's best".

Give me the prompt ready to copy, then two lines on what you added and why. Don't do the task itself."""),
    ("save-template", "Working with the AI", "Make a template from this chat", "Turns what worked into something to reuse", """Look back over this chat. Turn what worked into a template I can use again.

Next time it will be about: {{What changes from time to time}}

Keep what made the result good, also what I had to correct or repeat. Replace what changes with blanks written {{like this}}. Write it as a message from me, short and exact. Give me only the template first, then one line on when to use it. I will save it in the library myself."""),
]
