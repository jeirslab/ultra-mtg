# The home feed (portal/friends.py) reads who played whom from servatrice's game log. Read only.
{ config, lib, ... }:
{
  config = lib.mkIf config.services.ultra-mtg.enable {
    services.mysql.ensureUsers = [{
      name = "ultra-mtg-portal";
      ensurePermissions = {
        "servatrice.cockatrice_games" = "SELECT";
        "servatrice.cockatrice_games_players" = "SELECT";
      };
    }];
  };
}
