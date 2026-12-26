{ lib, pkgs, release, customDir }:
let
  fetchAsset = asset: pkgs.fetchurl {
    url = "https://github.com/whereareiam/forgejo-github-theme/releases/download/${release.${asset}.version}/theme-github-${asset}.tar.gz";
    inherit (release.${asset}) sha256;
  };
in
pkgs.runCommand "forgejo-github-theme-${release.base.version}" {
  meta.license = lib.licenses.asl20;
} ''
  mkdir -p "$out/public/assets/css" "$out/lib/tmpfiles.d"
  tar -xzf ${fetchAsset "base"} -C "$out/public/assets/css"
  tar -xzf ${fetchAsset "templates"} -C "$out"
  tar -xzf ${fetchAsset "wording"} --overwrite -C "$out"

  # The /etc link disappears on rollback, so Forgejo falls back to built-in assets.
  {
    for path in templates public/assets/img public/assets/js; do
      printf 'L+ %s/%s - - - - /etc/forgejo-github-theme/%s\n' ${lib.escapeShellArg customDir} "$path" "$path"
    done
    for asset in "$out"/public/assets/css/*; do
      path="public/assets/css/''${asset##*/}"
      printf 'L+ %s/%s - - - - /etc/forgejo-github-theme/%s\n' ${lib.escapeShellArg customDir} "$path" "$path"
    done
    for theme in anthracite solarized; do
      for variant in "" -dark -light; do
        printf 'r %s/public/assets/css/theme-%s%s.css - - - -\n' ${lib.escapeShellArg customDir} "$theme" "$variant"
      done
    done
  } > "$out/lib/tmpfiles.d/forgejo-github-theme.conf"
''
