# check: the patched servatrice's command zone, driven over the protocol.
{ runCommand, protobuf, python3, servatrice }:
runCommand "ultra-mtg-command-zone-test"
{ nativeBuildInputs = [ protobuf (python3.withPackages (p: [ p.protobuf p.websockets ])) ]; }
  ''
    mkdir pb
    cd ${servatrice.src}/libcockatrice_protocol/libcockatrice/protocol/pb
    protoc --python_out=$OLDPWD/pb -I . *.proto
    cd $OLDPWD
    HOME=$TMPDIR python3 ${../tests/command_zone.py} ${servatrice}/bin/servatrice pb
    touch $out
  ''
