# Moxfield and Archidekt deck sync (portal/moxfield.py): the daily run, and the portal user's access to server-side deck storage.
self:
{ config, lib, pkgs, ... }:
let
  cfg = config.services.ultra-mtg;
  system = pkgs.stdenv.hostPlatform.system;
  syncConfig = pkgs.writeText "ultra-mtg-moxfield.json" (builtins.toJSON {
    dbSocket = "/run/mysqld/mysqld.sock";
    dbUser = "ultra-mtg-portal";
  });
in
{
  options.services.ultra-mtg.moxfield.onCalendar = lib.mkOption {
    type = lib.types.str;
    default = "daily";
    description = "When ultra-mtg-moxfield syncs every player's Moxfield and Archidekt decks.";
  };

  config = lib.mkIf cfg.enable {
    services.mysql.ensureUsers = [{
      name = "ultra-mtg-portal";
      ensurePermissions = {
        "servatrice.cockatrice_decklist_files" = "SELECT, INSERT, UPDATE, DELETE";
        "servatrice.cockatrice_decklist_folders" = "SELECT, INSERT, DELETE";
      };
    }];
    systemd.services.ultra-mtg-moxfield = {
      description = "ultra-mtg: sync Moxfield and Archidekt decks into Cockatrice";
      # The portal creates the tables and mysql grants the access.
      after = [ "network-online.target" "mysql.service" "ultra-mtg-portal.service" ];
      wants = [ "network-online.target" ];
      requires = [ "mysql.service" ];
      startAt = cfg.moxfield.onCalendar;
      serviceConfig = {
        Type = "oneshot";
        User = "ultra-mtg-portal";
        Group = "ultra-mtg-portal";
        ExecStart = "${lib.getExe' self.packages.${system}.portal "ultra-mtg-moxfield"} ${syncConfig}";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
      };
    };
    systemd.timers.ultra-mtg-moxfield.timerConfig = { Persistent = true; RandomizedDelaySec = "1h"; };
  };
}
