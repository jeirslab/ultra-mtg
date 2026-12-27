# services.ultra-mtg.forge: Forge in the browser for the group (LAB-47), on its own hostname behind the same Authentik
# forward-auth. portal/forge_table.py starts Forge when a player opens it and stops it when nobody is connected;
# it also runs the deck tests. Forge's own link token is a second lock, so the proxy needs no player headers.
self:
{ config, lib, pkgs, ... }:
let
  cfg = config.services.ultra-mtg;
  forge = cfg.forge;
  inherit (pkgs.stdenv.hostPlatform) system;
in
{
  options.services.ultra-mtg.forge = {
    enable = lib.mkEnableOption "Forge in the browser and deck tests against its AI";
    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${system}.forge;
      defaultText = lib.literalExpression "ultra-mtg.packages.\${system}.forge";
    };
    port = lib.mkOption { type = lib.types.port; default = 8109; description = "Forge's web port, for the reverse proxy."; };
    controlPort = lib.mkOption { type = lib.types.port; default = 8110; description = "forge_table.py, on localhost for the portal."; };
    url = lib.mkOption {
      type = lib.types.str;
      description = "Public address of Forge. The reverse proxy there must do forward-auth, and send / without a token query to the portal's /forge/ with the player's headers: that page signs them in.";
      example = "https://forge.mtg.example.com/";
    };
    maxMemory = lib.mkOption { type = lib.types.str; default = "4G"; description = "Cap for the table and a deck test together, about 2 GB each."; };
  };

  config = lib.mkIf (cfg.enable && forge.enable) {
    services.ultra-mtg.portal.extraConfig = { forgeUrl = forge.url; forgeApi = "http://127.0.0.1:${toString forge.controlPort}"; };
    services.mysql.ensureUsers = [{
      name = "ultra-mtg-portal";
      ensurePermissions."servatrice.cockatrice_decklist_files" = "SELECT";
    }];

    users.users.ultra-mtg-forge = { isSystemUser = true; group = "ultra-mtg-forge"; };
    users.groups.ultra-mtg-forge = { };
    systemd.services.ultra-mtg-forge = {
      description = "ultra-mtg Forge table and deck tests";
      after = [ "network.target" ];
      wantedBy = [ "multi-user.target" ];
      environment = { HOME = "/var/lib/ultra-mtg-forge"; PYTHONUNBUFFERED = "1"; };
      serviceConfig = {
        User = "ultra-mtg-forge";
        Group = "ultra-mtg-forge";
        ExecStart = "${self.packages.${system}.portal}/bin/ultra-mtg-forge ${forge.package} ${lib.getExe' pkgs.jdk21_headless "java"} /var/lib/ultra-mtg-forge ${toString forge.controlPort} ${toString forge.port}";
        StateDirectory = "ultra-mtg-forge";
        StateDirectoryMode = "0700";
        Restart = "on-failure";
        RestartSec = 5;
        MemoryMax = forge.maxMemory;
        # A test that runs out of memory must not take the table down with it.
        OOMPolicy = "continue";
        Nice = 10;
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        # It fetches card pictures and decks from addresses players type: the LAN and tailnet are off limits.
        IPAddressDeny = [ "10.0.0.0/8" "172.16.0.0/12" "192.168.0.0/16" "100.64.0.0/10" "169.254.0.0/16" "fc00::/7" "fe80::/10" ];
        IPAddressAllow = [ "localhost" ] ++ cfg.portal.allowFrom ++ config.networking.nameservers;
      };
    };

    networking.firewall.extraCommands = lib.concatMapStrings (a: ''
      iptables -I nixos-fw -p tcp -s ${a} --dport ${toString forge.port} -j nixos-fw-accept
    '') cfg.portal.allowFrom;
    networking.firewall.extraStopCommands = lib.concatMapStrings (a: ''
      iptables -D nixos-fw -p tcp -s ${a} --dport ${toString forge.port} -j nixos-fw-accept 2>/dev/null || true
    '') cfg.portal.allowFrom;
  };
}
