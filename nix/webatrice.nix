# Webatrice (Cockatrice in the browser), built for the portal to serve at /web/.
# The protocol files come from the servatrice package's source, so client and server speak the same version.
# The source is our fork (GPL-2.0, upstream Cockatrice/Webatrice): on top of upstream it signs the player in
# from the portal's session.json and imports decks from a link through the portal's /web/deck-import.
{ buildNpmPackage, fetchgit, nodejs_22, servatrice }:
buildNpmPackage {
  pname = "webatrice";
  version = "0-unstable-2026-12-27";
  src = fetchgit {
    url = "https://git.jeirslab.xyz/jeirslab/webatrice.git";
    rev = "27ba7f0bdfbefd65d91edb6f6c8c223157163ef3";
    hash = "sha256-gp9n4nNxRW9P4bFavNUl8s73IKK1kC1NrICBTdYNVt8=";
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
    # A player's own picture for a real card has an id of ours where Scryfall's would be (portal/deck_tools.py).
    substituteInPlace packages/webatrice/src/ultraMtgCards.ts \
      --replace-fail "  const img = e.target;" "  const img = e.target;
      const own = img instanceof HTMLImageElement && /^https:\/\/api\.scryfall\.com\/cards\/c057a47e-0000-4000-8000-([0-9a-f]{12})/.exec(img.src);
      if (own) {
        (img as HTMLImageElement).src = '/feed/custom/art/' + own[1] + '.jpg';
        return;
      }"
    # The portal links to a deck as /web/#/deck/<id> (or #/decks). Webatrice routes in memory and only a
    # connected player may open a deck, so boot at the login and go there once signed in. The target is read
    # once, at load: a later reload is back to normal, and a re-render cannot lose it.
    cat >> packages/webatrice/src/ultraMtg.ts <<'TS'

    export const ultraMtgNext = /^#\/deck(s|\/\d+)$/.test(window.location.hash) ? window.location.hash.slice(1) : null;
    if (ultraMtgNext) {
      window.history.replaceState(null, document.title, window.location.pathname);
    }
    TS
    substituteInPlace packages/webatrice/src/AppShell.tsx \
      --replace-fail "import Routes from './AppShellRoutes';" "import Routes from './AppShellRoutes';
    import { ultraMtgNext } from './ultraMtg';" \
      --replace-fail "return saved ? [saved] : ['/'];" "return ultraMtgNext ? ['/login'] : saved ? [saved] : ['/'];"
    substituteInPlace packages/webatrice/src/features/login/Login.tsx \
      --replace-fail "const Login = () => {" "import { ultraMtgNext } from '../../ultraMtg';
    const Login = () => {" \
      --replace-fail "<Navigate to={RouteEnum.SERVER} />" "<Navigate to={ultraMtgNext ?? RouteEnum.SERVER} />"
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
