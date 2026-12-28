# The portal (stdlib Python plus pymysql, Pillow for proxies.py and card_maker.py, ReportLab for proxies.py) and
# the card feed sync (stdlib only). `checks.portal` runs their tests.
{ python3, runCommand, makeWrapper, dejavu_fonts }:
let
  py = python3.withPackages (ps: [ ps.pymysql ps.pillow ps.reportlab ps.cairosvg ]);
in
runCommand "ultra-mtg-portal" { nativeBuildInputs = [ makeWrapper ]; meta.mainProgram = "ultra-mtg-portal"; } ''
  mkdir -p $out/share/ultra-mtg $out/bin
  cp -r ${../portal/static} $out/share/ultra-mtg/static
  cp ${../portal/portal.py} $out/share/ultra-mtg/portal.py
  cp ${../portal/custom_cards.py} $out/share/ultra-mtg/custom_cards.py
  cp ${../portal/card_maker.py} $out/share/ultra-mtg/card_maker.py
  cp ${../portal/card_chat.py} $out/share/ultra-mtg/card_chat.py
  cp ${../portal/feed.py} $out/share/ultra-mtg/feed.py
  cp ${../portal/api.py} $out/share/ultra-mtg/api.py
  cp ${../portal/cards_api.py} $out/share/ultra-mtg/cards_api.py
  cp ${../portal/ai_cards.py} $out/share/ultra-mtg/ai_cards.py
  cp ${../portal/proxies.py} $out/share/ultra-mtg/proxies.py
  cp ${../portal/friends.py} $out/share/ultra-mtg/friends.py
  cp ${../portal/moxfield.py} $out/share/ultra-mtg/moxfield.py
  cp ${../portal/deck_links.py} $out/share/ultra-mtg/deck_links.py
  cp ${../portal/deck_tools.py} $out/share/ultra-mtg/deck_tools.py
  cp ${../portal/ai.py} $out/share/ultra-mtg/ai.py
  cp ${../portal/forge.py} $out/share/ultra-mtg/forge.py
  cp ${../portal/convoke.py} $out/share/ultra-mtg/convoke.py
  cp ${../portal/owned.py} $out/share/ultra-mtg/owned.py
  cp ${../portal/now.py} $out/share/ultra-mtg/now.py
  cp ${../portal/bots.py} $out/share/ultra-mtg/bots.py
  cp ${../portal/brackets.py} $out/share/ultra-mtg/brackets.py
  cp ${../portal/bans.py} $out/share/ultra-mtg/bans.py
  cp ${../portal/plugin.py} $out/share/ultra-mtg/plugin.py
  cp ${../portal/sync.py} $out/share/ultra-mtg/sync.py
  makeWrapper ${py}/bin/python3 $out/bin/ultra-mtg-portal --add-flags "-I $out/share/ultra-mtg/portal.py" --set ULTRA_MTG_FONTS ${dejavu_fonts}/share/fonts/truetype
  makeWrapper ${python3}/bin/python3 $out/bin/ultra-mtg-feed --add-flags "-I $out/share/ultra-mtg/feed.py"
  makeWrapper ${python3}/bin/python3 $out/bin/ultra-mtg-forge --add-flags "-I ${../portal/forge_table.py}"
  # -c, not the script path: -I would leave moxfield.py's directory (and portal.py) off sys.path.
  makeWrapper ${py}/bin/python3 $out/bin/ultra-mtg-moxfield \
    --add-flags "-I -c 'import sys; sys.path.insert(0, \"$out/share/ultra-mtg\"); import moxfield; moxfield.main()'"
''
