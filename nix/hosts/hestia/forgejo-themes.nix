{ lib, pkgs }:
let
  palettes = [ "anthracite" "solarized" ];
  themeDir = ./forgejo-themes;
  variants = palette: {
    ${palette} = pkgs.writeText "theme-${palette}.css" ''
      ${lib.removeSuffix "\n" (builtins.readFile (themeDir + "/theme-${palette}-dark.css"))}
      @media (prefers-color-scheme: light) {
      ${lib.removeSuffix "\n" (builtins.readFile (themeDir + "/theme-${palette}-light.css"))}
      }
    '';
    "${palette}-dark" = themeDir + "/theme-${palette}-dark.css";
    "${palette}-light" = themeDir + "/theme-${palette}-light.css";
  };
in
{
  assets = lib.mergeAttrsList (map variants palettes);
  names = [ "forgejo-auto" "forgejo-light" "forgejo-dark" ]
    ++ lib.concatMap (palette: [ palette "${palette}-dark" "${palette}-light" ]) palettes;
}
