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
[core]
  excludesFile = ~/.gitignore_global
[gpg]
  format = ssh
[credential "https://git.dcunha.io"]
  helper =
  helper = /run/paseo-git/git-credential-forgejo
EOF

{
  cat <<'EOF'
active = "git.dcunha.io"

[[hosts]]
name = "git.dcunha.io"
url = "https://git.dcunha.io"
active_login = "day-bot"
credential_store = "file"

[[hosts.logins]]
user = "day-bot"
kind = "pat"
EOF
  jq -eRrs 'rtrimstr("\n") | select(length > 0) | "token = " + @json' /run/paseo-git-secret/DAY_BOT_FJO_TOKEN
} > /run/paseo-fjo/hosts.toml

staging=$(mktemp -d /workspace/.paseo-clone.XXXXXXXX)
trap 'rm -rf "$staging"' EXIT
trap 'exit 1' HUP INT TERM

clone_if_missing() {
  owner=$1
  repo=$2
  shift 2
  destination="/workspace/$repo"
  if [ -e "$destination" ] || [ -L "$destination" ]; then
    if [ "$(git -C "$destination" rev-parse --show-toplevel)" != "$destination" ]; then
      printf 'Expected a Git checkout at %s\n' "$destination" >&2
      exit 1
    fi
    return
  fi

  git clone "$@" -- "https://git.dcunha.io/$owner/$repo.git" "$staging/$repo"
  mv -T -- "$staging/$repo" "$destination"
}

refresh_checkout() {
  owner=$1
  repo=$2
  checkout="/workspace/$repo"
  default_branch=$3
  canonical="https://git.dcunha.io/$owner/$repo.git"
  fetch_url=$(git -C "$checkout" remote get-url --all origin 2>/dev/null || true)
  push_url=$(git -C "$checkout" remote get-url --push --all origin 2>/dev/null || true)
  for url in "$fetch_url" "$push_url"; do
    case "$url" in
      "https://git.dcunha.io/$owner/$repo"|"https://git.dcunha.io/$owner/$repo.git"|\
      "https://git.dcunha.io/Exikle/$repo"|"https://git.dcunha.io/Exikle/$repo.git"|\
      "https://git.dcunha.io/exikle/$repo"|"https://git.dcunha.io/exikle/$repo.git") ;;
      *) printf 'Unexpected Forgejo origin for %s\n' "$repo" >&2; exit 1 ;;
    esac
  done
  [ "$fetch_url" = "$canonical" ] || git -C "$checkout" remote set-url origin "$canonical"
  push_url=$(git -C "$checkout" remote get-url --push --all origin)
  [ "$push_url" = "$canonical" ] || git -C "$checkout" remote set-url --push origin "$canonical"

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
clone_if_missing Exikle dotfiles --branch main
refresh_checkout Exikle dotfiles main

dotfiles_link="$HOME/.dotfiles"
if [ -L "$dotfiles_link" ] && [ "$(readlink -f -- "$dotfiles_link")" = "$dotfiles" ]; then
  :
elif [ -e "$dotfiles_link" ] || [ -L "$dotfiles_link" ]; then
  printf 'Expected %s to link to the dotfiles checkout\n' "$dotfiles_link" >&2
  exit 1
else
  ln -sT -- "$dotfiles" "$dotfiles_link"
fi

MISE_OVERRIDE_CONFIG_FILENAMES=mise.pod.toml mise -C "$dotfiles" bootstrap --only dotfiles,tools --yes

while IFS= read -r entry; do
  case "$entry" in
    */*) owner=${entry%%/*}; name=${entry#*/} ;;
    *) owner=Exikle; name=$entry ;;
  esac
  [ "$name" != dotfiles ] || continue
  clone_if_missing "$owner" "$name"
  refresh_checkout "$owner" "$name" ""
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
