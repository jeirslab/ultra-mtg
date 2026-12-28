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
        forge = pkgs.callPackage ./nix/forge-package.nix { };
        grimorio = pkgs.callPackage ./nix/grimorio.nix { };
        protocol-docs = pkgs.callPackage ./nix/protocol-docs.nix { inherit servatrice; };
        mtg-mcp = import ./nix/mtg-mcp-package.nix { pkgs = nixpkgs-mcp.legacyPackages.${pkgs.stdenv.hostPlatform.system}; };
        default = portal;
      });

      checks = forAll (pkgs: {
        portal = pkgs.runCommand "ultra-mtg-portal-tests" { } ''
          export ULTRA_MTG_FONTS=${pkgs.dejavu_fonts}/share/fonts/truetype
          cp -r ${./portal}/. . && ${pkgs.python3.withPackages (ps: [ ps.pillow ps.reportlab ps.cairosvg ])}/bin/python3 -m unittest -v test_portal test_feed test_custom_cards test_proxies test_friends test_card_maker test_card_chat test_ai_cards test_moxfield test_deck_tools test_ai test_forge test_plugin test_sync test_bots test_bans test_convoke test_brackets test_owned && touch $out
        '';
        commander = pkgs.callPackage ./nix/protocol-test.nix { inherit (self.packages.${pkgs.stdenv.hostPlatform.system}) servatrice; test = "commander"; };
        # docs/protocol/ is generated; this fails when it is out of date: nix build .#protocol-docs, copy result/* there.
        protocol-docs = pkgs.runCommand "ultra-mtg-protocol-docs-current" { } ''
          diff -r ${self.packages.${pkgs.stdenv.hostPlatform.system}.protocol-docs} ${./docs/protocol} && touch $out
        '';
        match-log = pkgs.callPackage ./nix/protocol-test.nix { inherit (self.packages.${pkgs.stdenv.hostPlatform.system}) servatrice; test = "match_log"; };
        mtg-mcp = pkgs.runCommand "ultra-mtg-mcp-tests" { } ''
          cp ${./portal}/*mtg_mcp.py . && HOME=$TMPDIR SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt ${self.packages.${pkgs.stdenv.hostPlatform.system}.mtg-mcp.py}/bin/python3 -m unittest -v test_mtg_mcp && touch $out
        '';
      });

      # services.ultra-mtg: MariaDB, servatrice and the portal on one host.
      nixosModules.default = import ./nix/module.nix self;

      formatter = forAll (pkgs: pkgs.nixpkgs-fmt);
    };
}
