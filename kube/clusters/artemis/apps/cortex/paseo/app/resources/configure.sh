#!/bin/sh
set +x
set -eu
umask 077

mkdir -p "$PASEO_HOME"
install -m 0600 /config/config.json "$PASEO_HOME/config.json"

install -m 0600 /run/paseo-git-secret/GIT_SIGNING_KEY /run/paseo-git/signing-key
install -m 0700 /config/git-credential-forgejo.sh /run/paseo-git/git-credential-forgejo
cat > "$GIT_CONFIG_GLOBAL" <<'EOF'
[user]
  name = Dixon D'Cunha
  email = Exikle@users.noreply.github.com
  signingKey = /run/paseo-git/signing-key
[commit]
  gpgSign = true
[gpg]
  format = ssh
[credential "https://git.dcunha.io"]
  helper =
  helper = /run/paseo-git/git-credential-forgejo
EOF
git config --file "$GIT_CONFIG_GLOBAL" include.path "$XDG_CONFIG_HOME/git/dotfiles.inc"

{
  cat <<'EOF'
active = "git.dcunha.io"

[[hosts]]
name = "git.dcunha.io"
url = "https://git.dcunha.io"
active_login = "Exikle"
credential_store = "file"

[[hosts.logins]]
user = "Exikle"
kind = "pat"
EOF
  jq -eRrs 'rtrimstr("\n") | select(length > 0) | "token = " + @json' /run/paseo-git-secret/FORGEJO_TOKEN
} > /run/paseo-fjo/hosts.toml

staging=$(mktemp -d /workspace/.paseo-clone.XXXXXXXX)
trap 'rm -rf "$staging"' EXIT
trap 'exit 1' HUP INT TERM

clone_if_missing() {
  repo=$1
  shift
  destination="/workspace/$repo"
  if [ -e "$destination" ] || [ -L "$destination" ]; then
    if [ "$(git -C "$destination" rev-parse --show-toplevel)" != "$destination" ]; then
      printf 'Expected a Git checkout at %s\n' "$destination" >&2
      exit 1
    fi
    return
  fi

  git clone "$@" -- "https://git.dcunha.io/Exikle/$repo.git" "$staging/$repo"
  mv -T -- "$staging/$repo" "$destination"
}

refresh_checkout() {
  repo=$1
  checkout="/workspace/$repo"
  default_branch=$2
  fetch_url=$(git -C "$checkout" remote get-url --all origin 2>/dev/null || true)
  push_url=$(git -C "$checkout" remote get-url --push --all origin 2>/dev/null || true)
  for url in "$fetch_url" "$push_url"; do
    case "$url" in
      "https://git.dcunha.io/Exikle/$repo"|"https://git.dcunha.io/Exikle/$repo.git"|\
      "https://git.dcunha.io/exikle/$repo"|"https://git.dcunha.io/exikle/$repo.git") ;;
      *) printf 'Unexpected Forgejo origin for %s\n' "$repo" >&2; exit 1 ;;
    esac
  done

  git -C "$checkout" fetch origin
  if [ -z "$default_branch" ]; then
    remote_head=$(git -C "$checkout" symbolic-ref --quiet refs/remotes/origin/HEAD || true)
    default_branch=${remote_head#refs/remotes/origin/}
  fi
  branch=$(git -C "$checkout" symbolic-ref --quiet --short HEAD || true)
  upstream=$(git -C "$checkout" rev-parse --symbolic-full-name '@{upstream}' 2>/dev/null || true)
  changes=$(git -C "$checkout" status --porcelain --untracked-files=normal)
  target="refs/remotes/origin/$default_branch"
  if [ -n "$default_branch" ] && [ "$branch" = "$default_branch" ] &&
    [ "$upstream" = "$target" ] && [ -z "$changes" ] &&
    git -C "$checkout" merge-base --is-ancestor HEAD "$target"; then
    git -C "$checkout" merge --ff-only --no-overwrite-ignore "$target"
  fi
}

dotfiles=/workspace/dotfiles
clone_if_missing dotfiles --branch main
refresh_checkout dotfiles main

opencode_config="$XDG_CONFIG_HOME/opencode"
legacy_loader="$opencode_config/plugins/home-infra.js"
legacy_json="$opencode_config/opencode.jsonc"
if { [ -f "$legacy_loader" ] && [ ! -L "$legacy_loader" ]; } ||
  { [ -f "$legacy_json" ] && [ ! -L "$legacy_json" ]; }; then
  legacy_config=$(mktemp -d "$XDG_CONFIG_HOME/opencode-before-dotfiles.XXXXXXXX")
  mv -T -- "$opencode_config" "$legacy_config/opencode"
  if [ -f "$legacy_config/opencode/plugins/home-infra.js" ] &&
    [ ! -L "$legacy_config/opencode/plugins/home-infra.js" ] &&
    [ -f "$XDG_CONFIG_HOME/mise/config.toml" ] && [ ! -L "$XDG_CONFIG_HOME/mise/config.toml" ]; then
    mv -- "$XDG_CONFIG_HOME/mise/config.toml" "$legacy_config/mise.toml"
  fi
fi

sh "$dotfiles/bootstrap-pod.sh"
export PATH="${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/shims:$PATH"
opencode_version=$(opencode --version)
# OpenCode 1.x fetches @opencode-ai/plugin for local plugins at startup, so it is installed here.
# 2.x resolves @opencode/plugin from its own runtime, and @opencode-ai/plugin has no 2.x release.
case "$opencode_version" in
  1.*) opencode_v1=true ;;
  *) opencode_v1=false ;;
esac
if [ "$opencode_v1" = true ] && { [ ! -f "$opencode_config/node_modules/@opencode-ai/plugin/package.json" ] ||
  ! jq -e --arg version "$opencode_version" '.packages[""].dependencies["@opencode-ai/plugin"] == $version' "$opencode_config/package-lock.json" >/dev/null 2>&1; }; then
  if [ ! -e "$opencode_config/package.json" ] && [ ! -e "$opencode_config/package-lock.json" ]; then
    rm -rf -- "$opencode_config/node_modules"
  fi
  npm --prefix "$opencode_config" install --ignore-scripts --no-audit --no-fund --save-exact "@opencode-ai/plugin@$opencode_version"
fi
hk --cd "$dotfiles" install --mise

while IFS= read -r name; do
  [ "$name" != dotfiles ] || continue
  clone_if_missing "$name"
  refresh_checkout "$name" ""
  hk --cd "/workspace/$name" install --mise
done < /config/repositories.txt

home_infra=/workspace/home-infra
home_link="$HOME/home-infra"
if [ -L "$home_link" ] && [ "$(readlink -f -- "$home_link")" = "$home_infra" ]; then
  :
elif [ -e "$home_link" ] || [ -L "$home_link" ]; then
  printf 'Expected %s to link to the home-infra checkout\n' "$home_link" >&2
  exit 1
else
  ln -sT -- "$home_infra" "$home_link"
fi

artemis="$home_infra/kube/clusters/artemis"
install -m 0600 /config/kubeconfig.yaml "$artemis/kubeconfig"
ln -sfnT /var/run/secrets/talos.dev/config "$artemis/talosconfig"
