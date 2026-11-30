#!/usr/bin/env bash
# One-time setup on the grading server. Safe to re-run.
#   ./setup.sh                 check tools, create venv, fetch baselines, JPlag, Docker image
# Does not touch any other Docker image or container.
set -euo pipefail
cd "$(dirname "$0")"

PKU_COMMIT=6cf3c6a66b7e1fd37b7a8909fe0ea78fd360e0e6
JHU_COMMIT=ab699959f0d3eae8e59d8507ae2474a638c3d1d3
STANFORD_URL=https://web.stanford.edu/class/cs140/projects/pintos/pintos.tar.gz
STANFORD_SHA256=5eb3c5acaec7ef4268edadcabd60335fcf250165e3b5f34bc7c0f83ab26c0afb
JPLAG_VERSION=6.2.0   # 6.3+ needs Java 25
JPLAG_SHA256=f2d2b98ce57018d074be023583ce5d1801240e67dd37344ef7834e63ba7e521f
IMAGE=pkuflyingpig/pintos@sha256:1667137b13a88e85c001cb642a81792df9360d417358522e82ac0fbb49e8fff8

say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
need() { command -v "$1" >/dev/null || { echo "missing: $1 ($2)"; MISSING=1; }; }

say "checking tools"
MISSING=0
need docker   "apt install docker.io, add user to the docker group"
need python3  "python >= 3.10"
need java     "openjdk-21-jre-headless (JPlag)"
need git      "git"
need curl     "curl"
need unrar    "unrar (some students upload .rar)"
need pdftotext "poppler-utils (PDF design docs)"
[ "$MISSING" = 0 ] || exit 1
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "python >= 3.10 required"; exit 1; }
docker info >/dev/null 2>&1 || { echo "cannot talk to Docker daemon (is $USER in the docker group?)"; exit 1; }

say "python venv"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt

say "baselines"
mkdir -p baselines
fetch_git() {  # name url commit
  local dir=baselines/$1
  if [ ! -f "$dir/src/Makefile.build" ]; then
    rm -rf "$dir" && git clone -q "$2" "$dir" && git -C "$dir" checkout -q "$3" && rm -rf "$dir/.git"
  fi
}
fetch_git pku https://github.com/PKU-OS/pintos.git "$PKU_COMMIT"
fetch_git jhu https://github.com/jhu-cs318/pintos.git "$JHU_COMMIT"
if [ ! -f baselines/stanford/src/Makefile.build ]; then
  tmp=$(mktemp -d)
  curl -sfL -o "$tmp/p.tgz" "$STANFORD_URL"
  echo "$STANFORD_SHA256  $tmp/p.tgz" | sha256sum -c --quiet
  mkdir -p baselines/stanford && tar xzf "$tmp/p.tgz" -C "$tmp" && mv "$tmp/pintos/src" baselines/stanford/src
  rm -rf "$tmp"
fi

say "JPlag $JPLAG_VERSION"
mkdir -p tools
if [ ! -f tools/jplag.jar ] || ! echo "$JPLAG_SHA256  tools/jplag.jar" | sha256sum -c --quiet 2>/dev/null; then
  curl -sfL -o tools/jplag.jar \
    "https://github.com/jplag/JPlag/releases/download/v$JPLAG_VERSION/jplag-$JPLAG_VERSION-jar-with-dependencies.jar"
  echo "$JPLAG_SHA256  tools/jplag.jar" | sha256sum -c --quiet
fi

say "Docker image (pinned digest)"
docker image inspect "$IMAGE" >/dev/null 2>&1 || docker pull "$IMAGE"
echo "$IMAGE" > .image

say "ready. Next:  .venv/bin/python -m grader calibrate"
