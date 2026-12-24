# AI card maker (portal/card_maker.py): where the portal finds the LLM gateway and ComfyUI.
{ config, lib, ... }:
let
  cfg = config.services.ultra-mtg.cardMaker;
in
{
  options.services.ultra-mtg.cardMaker = {
    enable = lib.mkEnableOption "the AI card maker at /card-maker";
    llmUrl = lib.mkOption {
      type = lib.types.str;
      example = "http://10.0.0.2:4000/v1";
      description = "OpenAI-compatible endpoint that writes the cards. Keep it on your own network: prompts go there.";
    };
    llmModel = lib.mkOption { type = lib.types.str; default = "gpt-oss-20b"; };
    llmKeyFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "File holding the endpoint's API key, handed to the portal as a systemd credential.";
    };
    comfyUrl = lib.mkOption {
      type = lib.types.str;
      example = "http://10.0.0.2:8189";
      description = "ComfyUI with flux1-schnell-fp8.safetensors. It may be off; the page then says so.";
    };
  };
  config.systemd.services.ultra-mtg-portal.serviceConfig.LoadCredential =
    lib.mkIf (cfg.enable && cfg.llmKeyFile != null) [ "llm-key:${cfg.llmKeyFile}" ];
}
