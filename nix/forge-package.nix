# Forge's web client and its AI-against-AI simulator (LAB-47), GPL-3.0. Upstream publishes them only as daily builds and
# replaces the files each day, so our copy of one is kept in git.jeirslab.xyz/jeirslab/forge-build; its README says
# which build it is, what was left out, and how to take a newer one.
{ fetchgit }:
fetchgit {
  name = "forge-web-2.0.17-20261225";
  url = "https://git.jeirslab.xyz/jeirslab/forge-build.git";
  rev = "8cde452eba54e6c970f4d6020efc246fae77bc5a";
  hash = "sha256-JwVaUQYzcTh+Xk1xkh1/G4SHiYRTjPs1zWIu1nUiaDY=";
}
