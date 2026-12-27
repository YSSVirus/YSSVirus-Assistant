# llama.cpp's llama-server, built on your own machine.
#   BACKEND=cuda  CUDA 12.x (the last toolkit that supports Pascal cards like the GTX 1060, sm_61)
#   BACKEND=cpu   no GPU
# GGML_NATIVE=ON tunes the build for the CPU it is built on (AVX2/AVX-512), which is the
# machine it runs on, so it is noticeably faster than a generic build.
ARG BACKEND=cuda
ARG CUDA_VERSION=12.4.1
ARG UBUNTU=22.04

FROM nvidia/cuda:${CUDA_VERSION}-devel-ubuntu${UBUNTU} AS build-cuda
ENV CMAKE_FLAGS="-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=61;75;86;89"
FROM ubuntu:${UBUNTU} AS build-cpu
ENV CMAKE_FLAGS=""

FROM build-${BACKEND} AS build
ARG LLAMA_CPP_REF=v1.1.1
RUN apt-get update && apt-get install -y --no-install-recommends \
        git cmake build-essential ca-certificates libssl-dev \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch "${LLAMA_CPP_REF}" https://github.com/ggml-org/llama.cpp /src
WORKDIR /src
# libcuda.so.1 is only present at run time; link against the toolkit's stub.
RUN if [ -d /usr/local/cuda/lib64/stubs ]; then ln -s /usr/local/cuda/lib64/stubs/libcuda.so /usr/local/cuda/lib64/stubs/libcuda.so.1; fi; \
    LD_LIBRARY_PATH=/usr/local/cuda/lib64/stubs:$LD_LIBRARY_PATH \
    cmake -B build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DLLAMA_CURL=OFF \
          -DLLAMA_BUILD_TESTS=OFF -DGGML_NATIVE=ON ${CMAKE_FLAGS} \
    && cmake --build build --target llama-server -j"$(nproc)"

FROM nvidia/cuda:${CUDA_VERSION}-runtime-ubuntu${UBUNTU} AS run-cuda
FROM ubuntu:${UBUNTU} AS run-cpu

FROM run-${BACKEND}
RUN apt-get update && apt-get install -y --no-install-recommends curl libgomp1 libssl3 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /src/build/bin/llama-server /usr/local/bin/llama-server
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=5s --start-period=600s CMD curl -fs http://localhost:8080/health || exit 1
ENTRYPOINT ["llama-server"]
