# The portal: one stdlib Python file plus pymysql. `checks.portal` runs its tests.
{ python3, runCommand, makeWrapper }:
let
  py = python3.withPackages (ps: [ ps.pymysql ]);
in
runCommand "ultra-mtg-portal" { nativeBuildInputs = [ makeWrapper ]; meta.mainProgram = "ultra-mtg-portal"; } ''
  mkdir -p $out/share/ultra-mtg $out/bin
  cp ${../portal/portal.py} $out/share/ultra-mtg/portal.py
  makeWrapper ${py}/bin/python3 $out/bin/ultra-mtg-portal --add-flags "-I $out/share/ultra-mtg/portal.py"
''
