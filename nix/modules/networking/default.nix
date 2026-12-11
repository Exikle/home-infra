{ config, lib, ... }:
let
  cfg = config.homelab.networking;
  vlanName = bridge: "${cfg.trunkInterface}.${toString bridge.vlanId}";
  noRA = {
    IPv6AcceptRA = false;
    LinkLocalAddressing = "no";
  };
in
{
  options.homelab.networking = {
    trunkInterface = lib.mkOption {
      type = lib.types.str;
      description = "Interface that carries the tagged VLANs.";
    };
    primaryBridge = lib.mkOption {
      type = lib.types.str;
      description = "Bridge that must be online and uses the configured DNS servers.";
    };
    bridges = lib.mkOption {
      description = "Host bridges and the tagged VLANs that they carry.";
      type = lib.types.attrsOf (lib.types.submodule {
        options = {
          vlanId = lib.mkOption {
            type = lib.types.ints.between 1 4094;
            description = "VLAN tag for this bridge.";
          };
          ipv4Addresses = lib.mkOption {
            type = lib.types.listOf (lib.types.submodule {
              options = {
                address = lib.mkOption { type = lib.types.str; };
                prefixLength = lib.mkOption { type = lib.types.ints.between 0 32; };
              };
            });
            default = [ ];
            description = "Static IPv4 addresses for the host on this bridge.";
          };
        };
      });
    };
  };

  config = {
    networking = {
      useDHCP = false;
      useNetworkd = true;
      nftables.enable = true;
      vlans = lib.mapAttrs' (_: bridge: lib.nameValuePair (vlanName bridge) {
        id = bridge.vlanId;
        interface = cfg.trunkInterface;
      }) cfg.bridges;
      bridges = lib.mapAttrs (_: bridge: {
        interfaces = [ (vlanName bridge) ];
      }) cfg.bridges;
      interfaces = lib.mapAttrs (_: bridge: {
        ipv4.addresses = bridge.ipv4Addresses;
      }) (lib.filterAttrs (_: bridge: bridge.ipv4Addresses != [ ]) cfg.bridges);
    };

    boot.kernel.sysctl = {
      "net.bridge.bridge-nf-call-iptables" = 0;
      "net.bridge.bridge-nf-call-ip6tables" = 0;
      "net.bridge.bridge-nf-call-arptables" = 0;
    };

    systemd.network.networks = {
      "40-${cfg.trunkInterface}".networkConfig = noRA;
      "40-${cfg.primaryBridge}".ipv6AcceptRAConfig.UseDNS = false;
    } // lib.mapAttrs' (name: bridge: lib.nameValuePair "40-${vlanName bridge}" ({
      networkConfig = noRA;
    } // lib.optionalAttrs (name != cfg.primaryBridge) {
      linkConfig.RequiredForOnline = "no";
    })) cfg.bridges // lib.mapAttrs' (name: _: lib.nameValuePair "40-${name}" {
      matchConfig.Name = name;
      networkConfig = noRA;
      linkConfig.RequiredForOnline = "no";
    }) (lib.filterAttrs (name: _: name != cfg.primaryBridge) cfg.bridges);
  };
}
