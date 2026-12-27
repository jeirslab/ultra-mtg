# docs/protocol/ generated from the patched servatrice's .proto files (LAB-43): protocol.json and protocol.md.
{ runCommand, protobuf, python3, servatrice }:
runCommand "ultra-mtg-protocol-docs"
{ nativeBuildInputs = [ protobuf (python3.withPackages (p: [ p.protobuf ])) ]; }
  ''
    cd ${servatrice.src}/libcockatrice_protocol/libcockatrice/protocol/pb
    protoc --include_source_info --descriptor_set_out=$TMPDIR/protocol.bin -I . *.proto
    python3 ${../tools/protocol_docs.py} $TMPDIR/protocol.bin $out
  ''
