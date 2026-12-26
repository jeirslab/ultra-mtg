# services.ultra-mtg.bots: player accounts for bots (portal/bots.py), declared rather than made by hand.
{ config, lib, ... }:
let cfg = config.services.ultra-mtg;
in
{
  options.services.ultra-mtg.bots = lib.mkOption {
    type = lib.types.attrsOf lib.types.str;
    default = { };
    example = { ultra-bot = "/run/secrets/ultra-bot"; };
    description = "Bot players: Cockatrice name to the file holding its password. The portal creates and links the accounts at start.";
  };

  config = lib.mkIf (cfg.enable && cfg.bots != { }) {
    services.ultra-mtg.portal.extraConfig.bots = lib.attrNames cfg.bots;
    systemd.services.ultra-mtg-portal.serviceConfig.LoadCredential =
      lib.mapAttrsToList (name: file: "bot-${name}:${file}") cfg.bots;
    # A deck copied to a bot is written to the bot's storage only.
    services.mysql.ensureUsers = [{
      name = "ultra-mtg-portal";
      ensurePermissions."servatrice.cockatrice_decklist_files" = "SELECT, INSERT, UPDATE, DELETE";
    }];
  };
}
