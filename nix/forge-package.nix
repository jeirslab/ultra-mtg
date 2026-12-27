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
# always has one (portal/forge.py), so take the seat and the name at once.
runCommand build.name { nativeBuildInputs = [ unzip zip ]; } ''
  mkdir $out && ln -s ${build}/* $out/ && rm $out/forge-web.jar
  js=$(unzip -Z1 ${build}/forge-web.jar 'web/js/chunks/main-*.js')
  unzip -q ${build}/forge-web.jar "$js"
  substituteInPlace "$js" --replace-fail '$.canClaimHost||uW()' 'uW($.canClaimHost&&!$.hostPassword)' \
    --replace-fail 'function uW(){let e=Ds();e&&(' 'function uW(c){let e=Ds();e&&(c&&na({t:"claimHost",password:""}),'
  touch -d @315532800 "$js"
  cp ${build}/forge-web.jar $out/ && chmod u+w $out/forge-web.jar && zip -qX $out/forge-web.jar "$js"
''
