FROM hun1er/oracle-7-cxx-build-env-gnu AS builder
WORKDIR /work

# Docker skips the image entrypoint during RUN. It enables Python 3.8 and GCC.
SHELL ["/usr/local/bin/entrypoint.sh", "/bin/bash", "-ec"]
RUN python3 -m pip install --no-cache-dir --only-binary=:all: uv==0.13.5 patchelf==0.19.3

COPY .python-version pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --group build --no-install-project
COPY README.md LICENSE scripts/launcher.py ./
COPY src/ src/
RUN uv sync --locked --no-dev --group build

FROM builder AS compile-standalone
RUN .venv/bin/python -m nuitka launcher.py && build/launcher.dist/gold-forge --help

FROM builder AS compile-onefile
RUN .venv/bin/python -m nuitka --mode=onefile launcher.py && build/gold-forge --help

FROM scratch AS standalone
COPY --from=compile-standalone /work/build/launcher.dist/ /

FROM scratch AS onefile
COPY --from=compile-onefile /work/build/gold-forge /
