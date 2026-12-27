# Forge's web client and its AI-against-AI simulator (LAB-47), GPL-3.0. Upstream publishes them only as daily builds and
# replaces the files each day, so our copy of one is kept in git.jeirslab.xyz/jeirslab/forge-build; its README says
# which build it is, what was left out, and how to take a newer one.
{ fetchgit, runCommand, unzip, zip }:
let
  build = fetchgit {
    name = "forge-web-2.0.17-20261225";
    url = "https://git.jeirslab.xyz/jeirslab/forge-build.git";
    rev = "8cde452eba54e6c970f4d6020efc246fae77bc5a";
    hash = "sha256-JwVaUQYzcTh+Xk1xkh1/G4SHiYRTjPs1zWIu1nUiaDY=";
  };
in
# The first player at a table is asked for a name even when the page has one, because they may become its host. Ours
# always has one (portal/forge.py), so take the seat and the name at once. Deck lists and new games start on Commander:
# they start on Constructed otherwise, which hides everyone's decks. Decks of the other players get a tab of their own, and
# the player's own tab is picked once the decks are there, which takes seconds after a cold start.
runCommand build.name { nativeBuildInputs = [ unzip zip ]; } ''
  mkdir $out && ln -s ${build}/* $out/ && rm $out/forge-web.jar
  js=$(unzip -Z1 ${build}/forge-web.jar 'web/js/chunks/main-*.js')
  unzip -q ${build}/forge-web.jar "$js"
  substituteInPlace "$js" --replace-fail '$.canClaimHost||uW()' 'uW($.canClaimHost&&!$.hostPassword)' \
    --replace-fail 'function uW(){let e=Ds();e&&(' 'function uW(c){let e=Ds();e&&(c&&na({t:"claimHost",password:""}),' \
    --replace-fail '$.matchScore=[],Vp(),na({t:"decks"}))' '$.matchScore=[],Vp(),e.screen==="menu"&&na({t:"browseFormat",format:"Commander"}),na({t:"decks"}))' \
    --replace-fail 'V(r=>{r.browse={format:"Constructed"}}),t.browseFormat("Constructed")' 'V(r=>{r.browse={format:"Commander"}}),t.browseFormat("Commander")' \
    --replace-fail 'G(()=>D({query:te}),[te])' 'G(()=>D({query:te}),[te]),G(()=>{e.decks?.some(L=>L.source==="yours")&&D({source:"yours"})},[!!e.decks?.length])' \
    --replace-fail 'onClick:()=>n.openLobby(!r)' 'onClick:()=>{n.openLobby(!r),n.setFormat("Commander")}' \
    --replace-fail 'case"decks":$.decks=e.decks,' 'case"decks":$.decks=umtgDecks(e.decks),'
  cat >> "$js" <<'EOF'
function umtgDecks(decks) {
  const mine = "yours:/players/" + (Ds() ?? "").replace(/[^\p{L}\p{N}_-]/gu, "_") + "/";
  if (!decks.some(d => d.key.startsWith(mine))) return decks;
  return decks.map(d => d.key.startsWith("yours:/players/") && !d.key.startsWith(mine) ? { ...d, source: "friends" } : d);
}
EOF
  touch -d @315532800 "$js"
  cp ${build}/forge-web.jar $out/ && chmod u+w $out/forge-web.jar && zip -qX $out/forge-web.jar "$js"
''
