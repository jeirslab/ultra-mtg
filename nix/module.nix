# services.ultra-mtg: the Cockatrice server for friends on one host.
#
#   MariaDB (local socket only) ── servatrice (sql auth: registered names need their password,
#                                  unregistered names join as guests)
#                               └─ portal (behind Authentik forward-auth at the reverse proxy):
#                                  accounts linked to Authentik users, password changes, admin,
#                                  and the card feed (public /feed/*) that ultra-mtg-feed refreshes daily.
self:
{ config, lib, pkgs, ... }:
let
  cfg = config.services.ultra-mtg;
  system = pkgs.stdenv.hostPlatform.system;
  ini = (pkgs.formats.ini { }).generate "servatrice.ini" (lib.recursiveUpdate {
    server = {
      name = cfg.serverName;
      id = 1;
      host = "any";
      port = 4747;
      number_pools = 1;
      websocket_number_pools = 1;
      websocket_host = "any";
      websocket_port = 4748;
      statusupdate = 15000;
      writelog = 0; # journald has stdout
    };
    authentication = { method = "sql"; regonly = false; };
    # Websockets all arrive from the reverse proxy's address, so the default of 4 capped the whole table.
    security.max_users_per_address = 20;
    # Accounts are made in the portal, not from the client.
    registration.enabled = false;
    # The portal checks names the same way (portal.py valid_name).
    users = {
      minnamelength = 3;
      maxnamelength = 35;
      allowlowercase = true;
      allowuppercase = true;
      allownumerics = true;
      allowedpunctuation = "_.-";
      allowpunctuationprefix = false;
    };
    database = {
      type = "mysql";
      prefix = "cockatrice";
      hostname = "localhost"; # the local socket
      database = "servatrice";
      user = "servatrice";
      password = ""; # unix_socket auth
    };
    rooms = gameTypeIni // {
      method = "config";
      "roomlist\\size" = 1;
      "roomlist\\1\\name" = cfg.roomName;
      "roomlist\\1\\autojoin" = true;
      # Both must say "none": servatrice reads a missing privilegelevel as "" and lets only moderators join the room.
      "roomlist\\1\\permissionlevel" = "none";
      "roomlist\\1\\privilegelevel" = "none";
      "roomlist\\1\\joinmessage" = "Welcome to ${cfg.roomName}. Grab a seat and make a game.";
    };
  } cfg.servatriceSettings);
  # The room's game types. Webatrice presets 40 life for the one named "Commander".
  gameTypes = [ "Commander" "Standard" "Modern" "Casual" ];
  gameTypeIni = lib.listToAttrs (lib.imap1 (i: name:
    lib.nameValuePair "roomlist\\1\\game_types\\${toString i}\\name" name) gameTypes)
    // { "roomlist\\1\\game_types\\size" = lib.length gameTypes; };
  feedDir = "/var/lib/ultra-mtg-feed";
  portalConfig = pkgs.writeText "ultra-mtg-portal.json" (builtins.toJSON (cfg.portal.extraConfig // {
    inherit (cfg.portal) title port adminGroups apps logoutUrl host ticketUrl repoUrl;
    inherit feedDir;
    inherit (cfg) roomName;
    customDir = "/var/lib/ultra-mtg-custom";
    customMaxPerUser = cfg.customCards.maxPerUser;
    cardMaker = if cfg.cardMaker.enable then { inherit (cfg.cardMaker) llmUrl llmModel comfyUrl; } else null;
    cardChat = if cfg.cardChat.enable then { inherit (cfg.cardChat) url model; } else null;
    webDir = cfg.webatrice;
    matchDir = "/var/lib/servatrice/matches";
    playHost = cfg.playHost;
    lanHost = cfg.lanHost;
    pluginUserinfoUrl = cfg.portal.plugin.userinfoUrl;
    pluginGroups = cfg.portal.plugin.groups;
    mcpUrl = lib.optionalString cfg.mcp.enable "https://${cfg.mcp.host}/mcp"; # what Connect your AI shows
    inherit (cfg.portal.sync) accountUrl;
    syncSecretFile = cfg.portal.sync.secretFile;
    dbSocket = "/run/mysqld/mysqld.sock";
    dbUser = "ultra-mtg-portal";
  }));
in
{
  imports = [ ./bots.nix ./custom-cards.nix ./proxies.nix ./friends.nix ./card-maker.nix ./card-chat.nix (import ./moxfield.nix self) (import ./ai.nix self) (import ./forge.nix self) (import ./mtg-mcp.nix self) ];

  options.services.ultra-mtg = {
    enable = lib.mkEnableOption "the ultra-mtg Cockatrice server and portal";
    servatrice = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${system}.servatrice;
      defaultText = lib.literalExpression "ultra-mtg.packages.\${system}.servatrice";
    };
    webatrice = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${system}.webatrice;
      defaultText = lib.literalExpression "ultra-mtg.packages.\${system}.webatrice";
      description = "Webatrice build the portal serves at /web/ (signed-in players only).";
    };
    serverName = lib.mkOption { type = lib.types.str; default = "ultra-mtg"; };
    roomName = lib.mkOption { type = lib.types.str; default = "ultra-mtg"; };
    playHost = lib.mkOption {
      type = lib.types.str;
      description = "Public name Cockatrice clients connect to (websocket on 443 through the reverse proxy).";
      example = "ultra-mtg-play.example.com";
    };
    lanHost = lib.mkOption { type = lib.types.str; description = "LAN address for the native protocol (TCP 4747)."; };
    servatriceSettings = lib.mkOption {
      type = (pkgs.formats.ini { }).type;
      default = { };
      description = "servatrice.ini sections merged over the defaults above.";
    };
    portal = {
      extraConfig = lib.mkOption { type = lib.types.attrsOf lib.types.anything; default = { }; internal = true; description = "Keys other parts of the module add to the portal's JSON config."; };
      port = lib.mkOption { type = lib.types.port; default = 8080; };
      host = lib.mkOption {
        type = lib.types.str;
        description = "Public name of the portal; the card feed URL players give Oracle is https://<host>/feed/AllPrintings.json.xz.";
        example = "ultra-mtg.example.com";
      };
      title = lib.mkOption { type = lib.types.str; default = "ultra-mtg"; };
      allowFrom = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        description = "Addresses allowed to reach the portal port: the reverse proxy doing Authentik forward-auth. The portal trusts its X-Authentik-* headers.";
      };
      adminGroups = lib.mkOption { type = lib.types.listOf lib.types.str; default = [ "platform-admins" ]; };
      # The Claude Code plugin (LAB-17, portal/plugin.py): /plugin/* takes an Authentik access token instead of
      # forward-auth, so the reverse proxy must pass /plugin/* through without it.
      plugin = {
        userinfoUrl = lib.mkOption {
          type = lib.types.nullOr lib.types.str;
          default = null;
          example = "https://auth.example.com/application/o/userinfo/";
          description = "Authentik's OAuth userinfo endpoint, which checks the plugin's token; null switches /plugin/* off.";
        };
        groups = lib.mkOption {
          type = lib.types.listOf lib.types.str;
          default = [ "platform-admins" "users" "mtg" ];
          description = "Authentik groups whose members may use the plugin (get an AI seat).";
        };
      };
      # Authentik as the one place passwords and accounts are managed (portal/sync.py).
      sync = {
        secretFile = lib.mkOption {
          type = lib.types.nullOr lib.types.str;
          default = null;
          description = "File (readable by ultra-mtg-portal) with the bearer secret Authentik sends to /sync; null switches /sync off.";
        };
        accountUrl = lib.mkOption {
          type = lib.types.str;
          default = "";
          description = "Where a player changes their password; set, the portal no longer sets passwords itself.";
        };
      };
      logoutUrl = lib.mkOption { type = lib.types.str; default = "/outpost.goauthentik.io/sign_out"; };
      repoUrl = lib.mkOption {
        type = lib.types.str;
        default = "";
        example = "https://github.com/jeirslab/ultra-mtg";
        description = "Public code repository: the home page's NEW links its latest release, the footer its code. Empty shows neither.";
      };
      apps = lib.mkOption {
        type = lib.types.listOf (lib.types.submodule {
          options = {
            name = lib.mkOption { type = lib.types.str; };
            url = lib.mkOption { type = lib.types.nullOr lib.types.str; default = null; description = "Where it runs; null until it does."; };
            description = lib.mkOption { type = lib.types.str; default = ""; };
            status = lib.mkOption { type = lib.types.enum [ "live" "planned" ]; default = "planned"; };
            ticket = lib.mkOption { type = lib.types.str; default = ""; example = "LAB-9"; };
          };
        });
        default = [ ];
        description = "Unused since the portal is an app without the hub's table; kept so existing configs evaluate.";
      };
      ticketUrl = lib.mkOption {
        type = lib.types.str;
        default = "";
        description = "Prefix a row's ticket is appended to for its link; empty shows tickets as text.";
        example = "https://linear.app/example/issue/";
      };
    };
    feed.onCalendar = lib.mkOption {
      type = lib.types.str;
      default = "daily";
      description = "When ultra-mtg-feed checks MTGJSON for a new version and refreshes the token list.";
    };
  };

  config = lib.mkIf cfg.enable {
    services.mysql = {
      enable = true;
      package = lib.mkDefault pkgs.mariadb;
      # servatrice's INSERTs leave NOT NULL columns without defaults (getNextGameId); MariaDB's default strict
      # mode refuses them and game creation fails. This server's database is servatrice's alone.
      settings.mysqld = { sql_mode = "NO_ENGINE_SUBSTITUTION"; skip-networking = true; };
      # The schema has to match the servatrice binary, so it comes from that package's source (BOM stripped).
      initialDatabases = [{
        name = "servatrice";
        schema = pkgs.runCommand "servatrice-schema.sql" { } ''
          ${pkgs.perl}/bin/perl -pe 's/\x{ef}\x{bb}\x{bf}// if $.==1' ${cfg.servatrice.src}/servatrice/servatrice.sql > $out
        '';
      }];
      ensureDatabases = [ "ultra_mtg" ];
      ensureUsers = [
        { name = "servatrice"; ensurePermissions."servatrice.*" = "ALL PRIVILEGES"; }
        {
          name = "ultra-mtg-portal";
          ensurePermissions = {
            "servatrice.cockatrice_users" = "SELECT, INSERT, UPDATE, DELETE";
            "servatrice.cockatrice_bans" = "SELECT, DELETE"; # portal/bans.py; servatrice writes them
            "ultra_mtg.*" = "ALL PRIVILEGES";
          };
        }
      ];
    };

    users.users.servatrice = { isSystemUser = true; group = "servatrice"; home = "/var/lib/servatrice"; };
    users.groups.servatrice = { };
    systemd.services.servatrice = {
      description = "Servatrice (Cockatrice game server)";
      after = [ "network.target" "mysql.service" ];
      requires = [ "mysql.service" ];
      wantedBy = [ "multi-user.target" ];
      # One public event log per game, <game id>.jsonl (match-log.patch); the plugin's board history reads it.
      environment.ULTRA_MTG_MATCH_LOG_DIR = "/var/lib/servatrice/matches";
      # Cards that can be a commander (feed.py); read at each game start (commander.patch).
      environment.ULTRA_MTG_COMMANDERS = "${feedDir}/commanders.txt";
      serviceConfig = {
        User = "servatrice";
        Group = "servatrice";
        ExecStart = "${lib.getExe cfg.servatrice} --config ${ini}";
        WorkingDirectory = "/var/lib/servatrice";
        StateDirectory = "servatrice";
        Restart = "on-failure";
        RestartSec = 5;
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
      };
    };

    users.users.ultra-mtg-portal = { isSystemUser = true; group = "ultra-mtg-portal"; };
    users.groups.ultra-mtg-portal = { };
    systemd.services.ultra-mtg-portal = {
      description = "ultra-mtg portal";
      after = [ "mysql.service" ];
      requires = [ "mysql.service" ];
      wantedBy = [ "multi-user.target" ];
      serviceConfig = {
        User = "ultra-mtg-portal";
        Group = "ultra-mtg-portal";
        ExecStart = "${lib.getExe self.packages.${system}.portal} ${portalConfig}";
        Restart = "on-failure";
        RestartSec = 5;
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
      };
    };

    # The feed is written as the portal's user, so the portal can serve it; StateDirectory makes it 0755.
    systemd.services.ultra-mtg-feed = {
      description = "ultra-mtg card feed: mirror MTGJSON and the Cockatrice token list";
      after = [ "network-online.target" ];
      wants = [ "network-online.target" ];
      startAt = cfg.feed.onCalendar;
      serviceConfig = {
        Type = "oneshot";
        User = "ultra-mtg-portal";
        Group = "ultra-mtg-portal";
        ExecStart = "${lib.getExe' self.packages.${system}.portal "ultra-mtg-feed"} ${feedDir}";
        StateDirectory = "ultra-mtg-feed";
        StateDirectoryMode = "0755";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
      };
    };
    systemd.timers.ultra-mtg-feed.timerConfig = { Persistent = true; RandomizedDelaySec = "1h"; OnBootSec = "5min"; };

    networking.firewall.allowedTCPPorts = [ 4747 4748 ];
    # Only the reverse proxy reaches the portal: it is the one that checked the Authentik session.
    networking.firewall.extraCommands = lib.concatMapStrings (a: ''
      iptables -I nixos-fw -p tcp -s ${a} --dport ${toString cfg.portal.port} -j nixos-fw-accept
    '') cfg.portal.allowFrom;
    networking.firewall.extraStopCommands = lib.concatMapStrings (a: ''
      iptables -D nixos-fw -p tcp -s ${a} --dport ${toString cfg.portal.port} -j nixos-fw-accept 2>/dev/null || true
    '') cfg.portal.allowFrom;
  };
}
