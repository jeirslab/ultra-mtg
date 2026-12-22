# The public deck-building MCP (LAB-12): j4th/mtg-mcp-server (MIT) behind portal/mtg_mcp.py, which adds the
# sign-in (OAuth through Authentik), rate limits and the player's own names.
# `pkgs` is nixos-26.05: unstable's fastmcp is marked broken against its mcp 2.x.
{ pkgs }:
let
  inherit (pkgs) python3 fetchFromGitHub runCommand makeWrapper;
  upstream = python3.pkgs.buildPythonPackage {
    pname = "mtg-mcp-server";
    version = "3.0.0-unstable-2026-10-21";
    pyproject = true;
    src = fetchFromGitHub {
      owner = "j4th";
      repo = "mtg-mcp-server";
      rev = "51479f7af2bcd81db6419abad77406b6e9b5a5ba";
      hash = "sha256-rlJ3g7/7QgVKE+jF6x6GSY53LLnNbpuazUYGZvemz2U=";
    };
    build-system = [ python3.pkgs.uv-build ];
    # nixpkgs' uv_build is just under upstream's floor; the backend settings used are the same.
    postPatch = ''
      substituteInPlace pyproject.toml --replace-fail "uv_build>=0.10.9" "uv_build>=0.10.0"
    '';
    dependencies = with python3.pkgs; [ cachetools fastmcp httpx pydantic pydantic-settings tenacity structlog selectolax ];
    # smithery is only for hosting on smithery.ai (smithery.py, never imported here).
    pythonRemoveDeps = [ "smithery" ];
    pythonImportsCheck = [ "mtg_mcp_server.server" ];
  };
  py = python3.withPackages (ps: [ upstream ps.pymysql ]);
in
runCommand "ultra-mtg-mcp"
{
  nativeBuildInputs = [ makeWrapper ];
  meta.mainProgram = "ultra-mtg-mcp";
  passthru = { inherit py upstream; };
} ''
  mkdir -p $out/share/ultra-mtg $out/bin
  cp ${../portal/mtg_mcp.py} $out/share/ultra-mtg/mtg_mcp.py
  makeWrapper ${py}/bin/python3 $out/bin/ultra-mtg-mcp --add-flags "-I $out/share/ultra-mtg/mtg_mcp.py"
''
