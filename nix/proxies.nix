# Proxy printing (portal/proxies.py) lists and reads the player's own server decks.
{ config, lib, ... }:
{
  config = lib.mkIf config.services.ultra-mtg.enable {
    services.mysql.ensureUsers = [{
      name = "ultra-mtg-portal";
      ensurePermissions."servatrice.cockatrice_decklist_files" = "SELECT";
    }];
  };
}
