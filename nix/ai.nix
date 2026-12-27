# services.ultra-mtg.ai: play your decks against an AI (LAB-11). Grimório with Forge, on its own hostname (its web app
# calls /api at the root), behind the same Authentik forward-auth: the proxy sets Remote-User to the Authentik
# username, which owns the decks. The portal's /ai/ copies the player's Cockatrice decks in and redirects there.
# Settings everyone shares (AI keys, data folder, backups, update) are for portal.adminGroups (grimorio.patch), so the
# proxy must also set X-Authentik-Groups and drop the caller's copy.
# A game is a Java process of up to ~2.5 GB.
self:
{ config, lib, pkgs, ... }:
let
  cfg = config.services.ultra-mtg;
  ai = cfg.ai;
  python = pkgs.python3;
in
{
  options.services.ultra-mtg.ai = {
    enable = lib.mkEnableOption "play against the AI (Grimório and Forge)";
    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.grimorio;
      defaultText = lib.literalExpression "ultra-mtg.packages.\${system}.grimorio";
    };
    port = lib.mkOption { type = lib.types.port; default = 8107; };
    url = lib.mkOption {
      type = lib.types.str;
      description = "Public address of the AI table. The reverse proxy there must do forward-auth, drop any Remote-User the caller sent and set it to the Authentik username. / without a synced query goes to the portal's /ai/, which copies the decks in.";
      example = "https://grimorio.mtg.example.com/";
    };
    maxMemory = lib.mkOption { type = lib.types.str; default = "5G"; description = "Cap for the server and its games."; };
  };

  config = lib.mkIf (cfg.enable && ai.enable) {
    services.ultra-mtg.portal.extraConfig = { aiUrl = ai.url; aiApi = "http://127.0.0.1:${toString ai.port}"; };
    services.mysql.ensureUsers = [{
      name = "ultra-mtg-portal";
      ensurePermissions."servatrice.cockatrice_decklist_files" = "SELECT";
    }];

    users.users.ultra-mtg-ai = { isSystemUser = true; group = "ultra-mtg-ai"; };
    users.groups.ultra-mtg-ai = { };
    systemd.services.ultra-mtg-ai = {
      description = "ultra-mtg AI table (Grimorio and Forge)";
      after = [ "network.target" ];
      wantedBy = [ "multi-user.target" ];
      environment = {
        HOME = "/var/lib/ultra-mtg-ai";
        GRIMORIO_RUNTIME = "local";
        GRIMORIO_JAVA = lib.getExe' pkgs.jdk17_headless "java";
        GRIMORIO_FORGE_DIR = "${ai.package}/forge";
        GRIMORIO_VERSION = ai.package.version;
        PYTHONUNBUFFERED = "1";
        GRIMORIO_ADMIN_GROUPS = lib.concatStringsSep "|" cfg.portal.adminGroups;
      };
      # Card data is read-only and versioned with the package.
      preStart = ''
        ln -sfn ${ai.package}/share/data /var/lib/ultra-mtg-ai/data
        ln -sfn ${ai.package}/share/meta /var/lib/ultra-mtg-ai/meta
      '';
      serviceConfig = {
        User = "ultra-mtg-ai";
        Group = "ultra-mtg-ai";
        ExecStart = "${python}/bin/python3 ${ai.package}/app/server.py --host 0.0.0.0 --port ${toString ai.port} --data-dir /var/lib/ultra-mtg-ai";
        StateDirectory = "ultra-mtg-ai";
        Restart = "on-failure";
        RestartSec = 5;
        MemoryMax = ai.maxMemory;
        Nice = 10;
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        # It fetches URLs players type (deck import, card art): the LAN and tailnet are off limits.
        IPAddressDeny = [ "10.0.0.0/8" "172.16.0.0/12" "192.168.0.0/16" "100.64.0.0/10" "169.254.0.0/16" "fc00::/7" "fe80::/10" ];
        IPAddressAllow = [ "localhost" ] ++ cfg.portal.allowFrom ++ config.networking.nameservers;
      };
    };

    networking.firewall.extraCommands = lib.concatMapStrings (a: ''
      iptables -I nixos-fw -p tcp -s ${a} --dport ${toString ai.port} -j nixos-fw-accept
    '') cfg.portal.allowFrom;
    networking.firewall.extraStopCommands = lib.concatMapStrings (a: ''
      iptables -D nixos-fw -p tcp -s ${a} --dport ${toString ai.port} -j nixos-fw-accept 2>/dev/null || true
    '') cfg.portal.allowFrom;
  };
}
