# The card editor's chat with Claude (portal/card_chat.py): an OpenAI-compatible endpoint, its model and key.
{ config, lib, ... }:
let
  cfg = config.services.ultra-mtg.cardChat;
in
{
  options.services.ultra-mtg.cardChat = {
    enable = lib.mkEnableOption "the card editor's chat with Claude";
    url = lib.mkOption {
      type = lib.types.str;
      example = "http://10.0.0.2:8317/v1";
      description = "OpenAI-compatible endpoint. Players' messages, and their own cards, go there.";
    };
    model = lib.mkOption { type = lib.types.str; default = "claude-sonnet-5-5"; };
    keyFile = lib.mkOption {
      type = lib.types.str;
      description = "File holding the endpoint's API key, handed to the portal as a systemd credential.";
    };
  };
  config.systemd.services.ultra-mtg-portal.serviceConfig.LoadCredential =
    lib.mkIf cfg.enable [ "chat-key:${cfg.keyFile}" ];
}
