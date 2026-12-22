# The portal (stdlib Python plus pymysql) and the card feed sync (stdlib only). `checks.portal` runs their tests.
{ python3, runCommand, makeWrapper }:
let
  py = python3.withPackages (ps: [ ps.pymysql ]);
in
runCommand "ultra-mtg-portal" { nativeBuildInputs = [ makeWrapper ]; meta.mainProgram = "ultra-mtg-portal"; } ''
  mkdir -p $out/share/ultra-mtg $out/bin
  cp ${../portal/portal.py} $out/share/ultra-mtg/portal.py
  cp ${../portal/feed.py} $out/share/ultra-mtg/feed.py
  cp ${../portal/moxfield.py} $out/share/ultra-mtg/moxfield.py
  makeWrapper ${py}/bin/python3 $out/bin/ultra-mtg-portal --add-flags "-I $out/share/ultra-mtg/portal.py"
  makeWrapper ${python3}/bin/python3 $out/bin/ultra-mtg-feed --add-flags "-I $out/share/ultra-mtg/feed.py"
  # -c, not the script path: -I would leave moxfield.py's directory (and portal.py) off sys.path.
  makeWrapper ${py}/bin/python3 $out/bin/ultra-mtg-moxfield \
    --add-flags "-I -c 'import sys; sys.path.insert(0, \"$out/share/ultra-mtg\"); import moxfield; moxfield.main()'"
''
