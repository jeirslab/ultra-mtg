# Servatrice: nixpkgs' Cockatrice (client only) rebuilt with the server on and the client off.
{ cockatrice }:
cockatrice.overrideAttrs (o: {
  pname = "servatrice";
  # The Commander command zone (a server-side zone "command"; see the patch).
  patches = (o.patches or [ ]) ++ [ ./command-zone.patch ./commander-life.patch ];
  cmakeFlags = (o.cmakeFlags or [ ]) ++ [
    "-DWITH_SERVER=1"
    "-DWITH_CLIENT=0"
    "-DWITH_ORACLE=0"
    "-DWITH_DBCONVERTER=0"
    "-DTEST=0"
  ];
  meta = o.meta // { mainProgram = "servatrice"; };
})
