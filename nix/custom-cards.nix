# Players' own cards and sets (portal/custom_cards.py): their images live in a state directory of the portal.
{ lib, ... }:
{
  options.services.ultra-mtg.customCards.maxPerUser = lib.mkOption {
    type = lib.types.ints.unsigned;
    default = 200;
    description = "Most custom cards one player can have uploaded (images are up to 2 MiB each).";
  };
  config.systemd.services.ultra-mtg-portal.serviceConfig.StateDirectory = "ultra-mtg-custom";
}
