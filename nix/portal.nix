# The portal (stdlib Python plus pymysql, and Pillow and ReportLab for proxies.py) and the card feed sync (stdlib only). `checks.portal` runs their tests.
{ python3, runCommand, makeWrapper }:
let
  py = python3.withPackages (ps: [ ps.pymysql ps.pillow ps.reportlab ]);
in
runCommand "ultra-mtg-portal" { nativeBuildInputs = [ makeWrapper ]; meta.mainProgram = "ultra-mtg-portal"; } ''
  mkdir -p $out/share/ultra-mtg $out/bin
  cp ${../portal/portal.py} $out/share/ultra-mtg/portal.py
  cp ${../portal/custom_cards.py} $out/share/ultra-mtg/custom_cards.py
  cp ${../portal/feed.py} $out/share/ultra-mtg/feed.py
  cp ${../portal/art.py} $out/share/ultra-mtg/art.py
  cp ${../portal/proxies.py} $out/share/ultra-mtg/proxies.py
  makeWrapper ${py}/bin/python3 $out/bin/ultra-mtg-portal --add-flags "-I $out/share/ultra-mtg/portal.py"
  makeWrapper ${python3}/bin/python3 $out/bin/ultra-mtg-feed --add-flags "-I $out/share/ultra-mtg/feed.py"
''
