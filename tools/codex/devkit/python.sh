set -eu
curl -fsSL 'https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.14.11%2B20261215-x86_64-unknown-linux-gnu-install_only.tar.gz' -o python314.tar.gz
echo 'a4077fcbc4043af06bde0e6739bacc660dcbacb52d39d0f69287031f6113d018  python314.tar.gz' | sha256sum -c -
tar -xzf python314.tar.gz
python/bin/python3 -V
