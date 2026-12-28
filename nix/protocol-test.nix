# check: one of tests/<test>.py against the patched servatrice, driven over the protocol.
{ runCommand, protobuf, python3, servatrice, test }:
runCommand "ultra-mtg-${test}-test"
{ nativeBuildInputs = [ protobuf (python3.withPackages (p: [ p.protobuf p.websockets ])) ]; }
  ''
    mkdir pb
    cd ${servatrice.src}/libcockatrice_protocol/libcockatrice/protocol/pb
    protoc --python_out=$OLDPWD/pb -I . *.proto
    cd $OLDPWD
    cp ${../portal/friends.py} friends.py # match_log.py reads the log as the portal does
    HOME=$TMPDIR PYTHONPATH=$PWD python3 ${../tests}/${test}.py ${servatrice}/bin/servatrice pb
    touch $out
  ''
