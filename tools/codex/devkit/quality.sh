#!/usr/bin/env bash
set -euo pipefail
umask 077
kit=$(dirname "$(realpath "$0")")
d=$(realpath -m "${SAURES_DEVKIT:-$HOME/.local/share/saures-devkit}")
root=$(realpath "$kit/../../..")
case "$d/" in "$root/"*) echo 'Укажите каталог вне проекта' >&2; exit 1;; esac
test "$(uname -sm)" = 'Linux x86_64'
q=$d/quality
commands=(bin/{actionlint,ast-grep,crane,difft,greenmail,hadolint,skopeo,yq} debian/usr/bin/shellcheck env/bin/{ruff,pre-commit})
for dir in "$q" "$d/bin" "$d/uv-cache" "$q"/{downloads,bin,debian,env,env/bin}; do
    if [[ -L "$dir" ]]; then echo "Неожиданная ссылка $dir" >&2; exit 1; fi
done
for src in "${commands[@]}"; do
    dest=$d/bin/${src##*/}
    if [[ -L "$q/$src" ]] || { [[ -e "$dest" || -L "$dest" ]] && [[ $(readlink "$dest" || true) != "$q/$src" ]]; }; then
        echo "Конфликт установки $src" >&2
        exit 1
    fi
done
if [[ -d "$q/debian" ]]; then
    find "$q/debian" -type l -print0 | while IFS= read -r -d '' link; do
        case "$(realpath -m "$link")" in "$q"/debian/*) ;; *) exit 1 ;; esac
    done
fi
mkdir -p "$d/bin" "$q"/{downloads,bin,debian}
cd "$q"
export UV_CACHE_DIR="$d/uv-cache"
test -x env/bin/python || uv venv --python 3.12 env
uv pip install --python env/bin/python --only-binary=:all: --require-hashes -r "$kit/quality.lock"
while read -r url hash; do
    file=downloads/${url##*/}
    test ! -L "$file"
    if [[ ! -f $file ]] || ! echo "$hash  $file" | sha256sum --quiet -c - 2>/dev/null; then
        part=$(mktemp downloads/part.XXXXXXXX)
        curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 "$url" -o "$part"
        echo "$hash  $part" | sha256sum -c -
        mv -T "$part" "$file"
    fi
    case "$file" in
        *.deb) dpkg-deb -x "$file" debian ;;
        *actionlint*) tar -xzf "$file" -C bin actionlint ;;
        *difft*) tar -xzf "$file" -C bin difft ;;
        *go-containerregistry*) tar -xzf "$file" -C bin crane ;;
        *app-*.zip) unzip -p "$file" ast-grep > bin/ast-grep; chmod 700 bin/ast-grep ;;
        *hadolint*) install -m 700 "$file" bin/hadolint ;;
        *yq_linux*) install -m 700 "$file" bin/yq ;;
        *.jar) ln -sfnT "$file" greenmail.jar ;;
        *) exit 2 ;;
    esac
done < "$kit/quality.assets"
cat > bin/skopeo <<'SHELL'
#!/usr/bin/env bash
set -eu
base=$(dirname "$(realpath "$0")")/../debian/usr
export LD_LIBRARY_PATH="$base/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$base/bin/skopeo" "$@"
SHELL
cat > bin/greenmail <<'SHELL'
#!/usr/bin/env bash
set -eu
exec java -Dgreenmail.setup.test.smtp -Dgreenmail.setup.test.imap \
    -Dgreenmail.smtp.hostname=127.0.0.1 -Dgreenmail.imap.hostname=127.0.0.1 -Dgreenmail.auth.disabled \
    -jar "$(dirname "$(realpath "$0")")/../greenmail.jar"
SHELL
chmod 700 bin/{greenmail,skopeo}
for src in "${commands[@]}"; do
    test -x "$src"
    dest=$d/bin/${src##*/}
    if [[ $(readlink "$dest" || true) != "$q/$src" ]]; then
        ln -sT "$q/$src" "$dest"
    fi
done
"$d/bin/skopeo" --version
"$d/bin/pre-commit" --version
