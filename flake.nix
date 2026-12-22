{
  description = "ultra-mtg: Cockatrice for friends. Servatrice, an Authentik portal with linked accounts, and companion tools";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (s: f nixpkgs.legacyPackages.${s});
    in
    {
      packages = forAll (pkgs: rec {
        servatrice = pkgs.callPackage ./nix/servatrice.nix { };
        portal = pkgs.callPackage ./nix/portal.nix { };
        webatrice = pkgs.callPackage ./nix/webatrice.nix { inherit servatrice; };
        default = portal;
      });

      checks = forAll (pkgs: {
        portal = pkgs.runCommand "ultra-mtg-portal-tests" { } ''
          cp ${./portal}/*.py . && ${pkgs.python3}/bin/python3 -m unittest -v test_portal test_feed && touch $out
        '';
        command-zone = pkgs.callPackage ./nix/command-zone.nix { inherit (self.packages.${pkgs.stdenv.hostPlatform.system}) servatrice; };
      });

      # services.ultra-mtg: MariaDB, servatrice and the portal on one host.
      nixosModules.default = import ./nix/module.nix self;

      formatter = forAll (pkgs: pkgs.nixpkgs-fmt);
    };
}
