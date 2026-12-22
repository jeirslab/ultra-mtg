# Grimório (deck builder with play-against-Forge in the browser), as its Dockerfile builds it, without Docker:
# web/dist, the server's .py files, Forge 2.0.15 trimmed for headless games, Grimório's Forge launchers and the
# release's card data. LICENCE: Grimório is PolyForm Noncommercial 1.0.0 (private, noncommercial use among friends
# is permitted; no commercial use, ever); its Forge classes and Forge itself are GPL-3.0.
{ lib, stdenvNoCC, fetchFromGitHub, fetchurl, buildNpmPackage, python3, jdk17_headless, unzip }:
let
  version = "1.13.169";
  src = fetchFromGitHub {
    owner = "hubertdungen";
    repo = "grimorio";
    rev = "v${version}";
    hash = "sha256-jgvKBNDWMxcerAL+xoOYrrGquHMXSM9bmysb1oTmUQg=";
  };
  web = buildNpmPackage {
    pname = "grimorio-web";
    inherit version src;
    sourceRoot = "${src.name}/web";
    npmDepsHash = "sha256-8nGXXEgr05ScDsVGFpOgGRE2B3YWFyBfNPLtpWsrqvY=";
    env.GRIMORIO_BUILD = version;
    # "Classic Forge" needs Docker and noVNC, which this setup does not run: only Grimorio's own table is offered.
    postPatch = ''
      substituteInPlace src/Play.jsx --replace-fail "native && modo === 'grimorio'" "native"
      sed -i "/setModo('classico')/,+1d" src/Play.jsx
      # Joining rooms/Taverns on other Grimorio servers is switched off (server.py 403s it): no #levar dialog, no buttons for it.
      substituteInPlace src/App.jsx --replace-fail "const levarOf = () => (" "const levarOf = () => null && ("
      printf '%s\n' 'a[href^="#levar"], .fr-home, .tv-farbar, .tv-ch:has(.tv-far) { display: none !important; }' >> src/friendroom.css
    '';
    buildPhase = "npx vite build --logLevel warn";
    installPhase = "cp -r dist $out";
  };
  forgeRelease = fetchurl {
    url = "https://github.com/Card-Forge/forge/releases/download/forge-2.0.15/forge-installer-2.0.15.tar.bz2";
    sha256 = "4468f182b60f6ca62d89697baa208981085af744f116781af751c611826db600";
  };
  cardData = fetchurl {
    url = "https://github.com/hubertdungen/grimorio/releases/download/v${version}/grimorio-data.zip";
    sha256 = "42f706d4e74f57f3178e76c9d55c7eb15cd1d90e45d1b65ccc82d76d2a27f3a3";
  };
in
stdenvNoCC.mkDerivation {
  pname = "grimorio";
  inherit version src;
  nativeBuildInputs = [ python3 jdk17_headless unzip ];
  # Shared settings are admin-only.
  # A public-tunnel button and "join another server by URL" have no place behind our sign-in.
  patches = [ ./grimorio.patch ];
  postPatch = "patchShebangs build/forge/build.sh";
  buildPhase = ''
    python3 -c 'import ast, glob; [ast.parse(open(f).read(), f) for f in glob.glob("*.py")]'
    mkdir work && ln -s ${forgeRelease} work/forge-installer-2.0.15.tar.bz2
    python3 packaging/build.py forge "$PWD/work"
    JAVAC=javac GRIMORIO_DATA_DIR="$PWD/work" build/forge/build.sh
    python3 -c 'import sys; sys.path.insert(0, "packaging"); import build; build.apply_ext("work/forge", "work/forge-ext")'
  '';
  installPhase = ''
    mkdir -p $out/app/web $out/share
    cp *.py $out/app/
    cp -r ${web} $out/app/web/dist
    cp -r work/forge work/forge-ext $out/
    unzip -q ${cardData} -d $out/share
    cp LICENSE NOTICE $out/
    cp build/forge/LICENSE $out/LICENSE-GPL-3.0.txt
  '';
  dontFixup = true;
  meta = {
    homepage = "https://github.com/hubertdungen/grimorio";
    license = [ lib.licenses.gpl3Only ]; # plus PolyForm Noncommercial for Grimório itself, see above
  };
}
