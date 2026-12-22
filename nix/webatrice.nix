# Webatrice (Cockatrice in the browser), built for the portal to serve at /web/.
# The protocol files come from the servatrice package's source, so client and server speak the same version.
# The source is our fork (GPL-2.0, upstream Cockatrice/Webatrice): on top of upstream it signs the player in
# from the portal's session.json and imports decks from a link through the portal's /web/deck-import.
{ buildNpmPackage, fetchgit, nodejs_22, servatrice }:
buildNpmPackage {
  pname = "webatrice";
  version = "0-unstable-2026-12-22";
  src = fetchgit {
    url = "https://git.jeirslab.xyz/jeirslab/webatrice.git";
    rev = "6b7390b2327b5d7031e6be078d52d6f9f216a83a";
    hash = "sha256-LGo/T97ZYqPfTmIE2qy2jwL5924GWrtdBvqV9z6u8F4=";
  };
  nodejs = nodejs_22;
  npmDepsHash = "sha256-aW5OTdsxNF7bym8kQZ+PBPCbij4X9xot9GjVpvoK3Ts=";
  # `prepare` fetches a git submodule; the protocol files are copied in below instead.
  npmFlags = [ "--ignore-scripts" ];
  postPatch = ''
    mkdir -p vendor/cockatrice
    cp -r ${servatrice.src}/libcockatrice_protocol vendor/cockatrice/
    chmod -R u+w vendor
    echo ultra-mtg > packages/webatrice/public/version.txt
  '';
  buildPhase = ''
    runHook preBuild
    patchShebangs node_modules
    npm run -w @cockatrice/sockatrice proto:generate
    npm run -w @cockatrice/sockatrice build
    npm run -w @cockatrice/datatrice build
    (cd packages/webatrice && node prebuild.js -i18nOnly && npx vite build --base=/web/)
    runHook postBuild
  '';
  installPhase = ''
    runHook preInstall
    cp -r packages/webatrice/build $out
    runHook postInstall
  '';
}
