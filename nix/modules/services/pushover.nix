{ config, lib, pkgs, ... }:
let
  cfg = config.homelab.pushover;
in
{
  options.homelab.pushover.failureServices = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = [ ];
    description = ''
      Services that send a Pushover message when they fail, at most one an hour
      for each service. The keys are read from
      /var/lib/pushover/token and /var/lib/pushover/user, with no trailing newline.
    '';
  };

  config = lib.mkIf (cfg.failureServices != [ ]) {
    systemd.services = lib.genAttrs cfg.failureServices (_: {
      onFailure = [ "pushover-failure@%n.service" ];
    }) // {
      "pushover-failure@" = {
        description = "Pushover message for failed unit %i";
        wants = [ "network-online.target" ];
        after = [ "network-online.target" ];
        scriptArgs = "%i";
        serviceConfig = {
          Type = "oneshot";
          DynamicUser = true;
          RuntimeDirectory = "pushover-failure";
          RuntimeDirectoryPreserve = true;
          LoadCredential = [
            "token:/var/lib/pushover/token"
            "user:/var/lib/pushover/user"
          ];
        };
        script = ''
          stamp="$RUNTIME_DIRECTORY/$1"
          if [[ -n "$(find "$stamp" -mmin -60 2>/dev/null)" ]]; then
            exit 0
          fi
          ${lib.getExe pkgs.curl} --silent --show-error --fail --output /dev/null \
            --max-time 20 --retry 5 --retry-all-errors \
            --form "token=<$CREDENTIALS_DIRECTORY/token" \
            --form "user=<$CREDENTIALS_DIRECTORY/user" \
            --form-string "title=${config.networking.hostName}: service failed" \
            --form-string "message=$1 failed (''${MONITOR_SERVICE_RESULT:-unknown}). Check: journalctl -u $1" \
            https://api.pushover.net/1/messages.json
          touch "$stamp"
        '';
      };
    };
  };
}
