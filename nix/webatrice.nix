# Webatrice (Cockatrice in the browser), built for the portal to serve at /web/.
# The protocol files come from the servatrice package's source, so client and server speak the same version.
# webatrice-bootstrap.patch: the build reads session.json from the portal and logs the player in.
{ buildNpmPackage, fetchFromGitHub, nodejs_22, servatrice }:
buildNpmPackage {
  pname = "webatrice";
  version = "0-unstable-2026-08-25";
  src = fetchFromGitHub {
    owner = "Cockatrice";
    repo = "Webatrice";
    rev = "e4777017436e42b616067db1195b9caad8bb6dc4";
    hash = "sha256-BbpjdvPh8zmO4b7HUvM4mm875QlDvaBndNcH7UKvd/s=";
  };
  patches = [ ./webatrice-bootstrap.patch ];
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
