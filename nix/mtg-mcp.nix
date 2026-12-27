# services.ultra-mtg.mcp (LAB-12): the public deck-building MCP (portal/mtg_mcp.py). The reverse proxy gives it
# a public name with no forward-auth: it does its own OAuth, against one Authentik application.
self:
{ config, lib, pkgs, ... }:
let
  top = config.services.ultra-mtg;
  cfg = top.mcp;
  configFile = pkgs.writeText "ultra-mtg-mcp.json" (builtins.toJSON ({
    inherit (cfg) port redirectUris limits;
    baseUrl = "https://${cfg.host}";
    oidc = { inherit (cfg.oidc) configUrl clientId; };
    dbSocket = "/run/mysqld/mysqld.sock";
    dbUser = "ultra-mtg-mcp";
  } // lib.optionalAttrs top.forge.enable { portalUrl = "http://127.0.0.1:${toString top.portal.port}"; }));
in
{
  options.services.ultra-mtg.mcp = {
    enable = lib.mkEnableOption "the public deck-building MCP server";
    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.mtg-mcp;
      defaultText = lib.literalExpression "ultra-mtg.packages.\${system}.mtg-mcp";
    };
    host = lib.mkOption {
      type = lib.types.str;
      description = ''
        Public name; players add https://<host>/mcp to their assistant. It may be the portal's: then the proxy sends
        /mcp, /authorize, /token, /register, /consent, /auth/callback, /art/* and /.well-known/oauth-* here.
      '';
      example = "mtg-mcp.example.com";
    };
    port = lib.mkOption { type = lib.types.port; default = 8090; };
    allowFrom = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = top.portal.allowFrom;
      defaultText = lib.literalExpression "config.services.ultra-mtg.portal.allowFrom";
      description = "The reverse proxy's addresses.";
    };
    oidc = {
      configUrl = lib.mkOption {
        type = lib.types.str;
        example = "https://auth.example.com/application/o/ultra-mtg-mcp/.well-known/openid-configuration";
      };
      clientId = lib.mkOption { type = lib.types.str; default = "ultra-mtg-mcp"; };
      clientSecretFile = lib.mkOption { type = lib.types.str; description = "File holding the client secret."; };
    };
    redirectUris = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      description = "Where an MCP client may be sent back after sign-in (* matches).";
      default = [
        "https://claude.ai/api/mcp/auth_callback"
        "https://claude.com/api/mcp/auth_callback"
        "https://chatgpt.com/connector_platform_oauth_redirect"
        "https://chatgpt.com/connector/oauth/*"
        "https://grok.com/*"
        # Desktop and command-line clients (Claude Code, MCP Inspector).
        "http://localhost:*"
        "http://127.0.0.1:*"
      ];
    };
    bulkData = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Load Scryfall's card dump for the tools that search all cards. Needs about 2.3 GB while loading, 1.3 GB after.";
    };
    limits = lib.mkOption {
      type = lib.types.attrsOf lib.types.number;
      default = { };
      example = { perUser = 2; perUserBurst = 30; total = 8; totalBurst = 60; };
      description = "Requests per second and bursts, per player and in total.";
    };
  };

  config = lib.mkIf (top.enable && cfg.enable) {
    services.mysql.ensureUsers = [
      { name = "ultra-mtg-mcp"; ensurePermissions."ultra_mtg.*" = "SELECT"; }
    ];
    users.users.ultra-mtg-mcp = { isSystemUser = true; group = "ultra-mtg-mcp"; };
    users.groups.ultra-mtg-mcp = { };
    systemd.services.ultra-mtg-mcp = {
      description = "ultra-mtg deck-building MCP";
      after = [ "network-online.target" "mysql.service" ];
      wants = [ "network-online.target" "mysql.service" ];
      wantedBy = [ "multi-user.target" ];
      environment = {
        FASTMCP_HOME = "/var/lib/ultra-mtg-mcp"; # registered clients and their tokens, encrypted
        FASTMCP_CHECK_FOR_UPDATES = "off";
        # caio's default, io_uring, loses the wake-up of a read that has to go to disk: the first sign-in after a
        # restart then hangs with the client store's lock held, and every later one behind it.
        CAIO_IMPL = "thread";
        # Scryfall answers 429 well before upstream's default of ten requests a second.
        MTG_MCP_SCRYFALL_RATE_LIMIT_MS = "500";
        MTG_MCP_ENABLE_BULK_DATA = lib.boolToString cfg.bulkData;
        # A reload holds the old and the new dump at once, so not twice a day.
        MTG_MCP_BULK_DATA_REFRESH_HOURS = "168";
      };
      serviceConfig = {
        User = "ultra-mtg-mcp";
        Group = "ultra-mtg-mcp";
        ExecStart = "${lib.getExe cfg.package} ${configFile}";
        LoadCredential = "oidc-secret:${cfg.oidc.clientSecretFile}";
        StateDirectory = "ultra-mtg-mcp";
        StateDirectoryMode = "0700";
        WorkingDirectory = "/var/lib/ultra-mtg-mcp";
        # It reads the sign-in service's settings at start, so it retries until that answers.
        Restart = "on-failure";
        RestartSec = 10;
        MemoryMax = "4G"; # the guest also runs the game server
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
      };
    };

    networking.firewall.extraCommands = lib.concatMapStrings (a: ''
      iptables -I nixos-fw -p tcp -s ${a} --dport ${toString cfg.port} -j nixos-fw-accept
    '') cfg.allowFrom;
    networking.firewall.extraStopCommands = lib.concatMapStrings (a: ''
      iptables -D nixos-fw -p tcp -s ${a} --dport ${toString cfg.port} -j nixos-fw-accept 2>/dev/null || true
    '') cfg.allowFrom;
  };
}
