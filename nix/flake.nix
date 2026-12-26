{
  description = "NixOS for hestia";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
    comin = {
      url = "github:nlewo/comin";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.treefmt-nix.inputs.nixpkgs.follows = "nixpkgs";
    };
    disko = {
      url = "github:nix-community/disko";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = { nixpkgs, comin, disko, ... }: {
    nixosConfigurations = {
      hestia = nixpkgs.lib.nixosSystem {
        modules = [
          comin.nixosModules.default
          { nixpkgs.overlays = [ comin.overlays.default ]; }
          disko.nixosModules.disko
          ./hosts/hestia/configuration.nix
        ];
      };

      hestia-installer = nixpkgs.lib.nixosSystem {
        modules = [ ./hosts/hestia-installer/configuration.nix ];
      };
    };
  };
}
