{
  description = "ultra-mtg: Cockatrice for friends. Servatrice, an Authentik portal with linked accounts, and companion tools";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  # For the deck-building MCP only (nix/mtg-mcp-package.nix says why).
  inputs.nixpkgs-mcp.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { self, nixpkgs, nixpkgs-mcp }:
    let
      systems = [ "x86_64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (s: f nixpkgs.legacyPackages.${s});
    in
    {
      packages = forAll (pkgs: rec {
        servatrice = pkgs.callPackage ./nix/servatrice.nix { };
        portal = pkgs.callPackage ./nix/portal.nix { };
        webatrice = pkgs.callPackage ./nix/webatrice.nix { inherit servatrice; };
        mtg-mcp = import ./nix/mtg-mcp-package.nix { pkgs = nixpkgs-mcp.legacyPackages.${pkgs.stdenv.hostPlatform.system}; };
        default = portal;
      });

      checks = forAll (pkgs: {
        portal = pkgs.runCommand "ultra-mtg-portal-tests" { } ''
          cp ${./portal}/*.py . && ${pkgs.python3}/bin/python3 -m unittest -v test_portal test_feed && touch $out
        '';
        mtg-mcp = pkgs.runCommand "ultra-mtg-mcp-tests" { } ''
          cp ${./portal}/*mtg_mcp.py . && HOME=$TMPDIR SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt ${self.packages.${pkgs.stdenv.hostPlatform.system}.mtg-mcp.py}/bin/python3 -m unittest -v test_mtg_mcp && touch $out
        '';
      });

      # services.ultra-mtg: MariaDB, servatrice and the portal on one host.
      nixosModules.default = import ./nix/module.nix self;

      formatter = forAll (pkgs: pkgs.nixpkgs-fmt);
    };
}
