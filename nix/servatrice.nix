# Servatrice: nixpkgs' Cockatrice (client only) rebuilt with the server on and the client off.
{ cockatrice }:
cockatrice.overrideAttrs (o: {
  pname = "servatrice";
  # no-password-change.patch: passwords are Authentik's (portal/sync.py), so a client may not change its own.
  # commander.patch: commanders start on the table, found anywhere in the deck. match-log.patch: the public match log
  # ($ULTRA_MTG_MATCH_LOG_DIR/<game id>.jsonl, see match-log.patch).
  patches = (o.patches or [ ]) ++ [ ./commander.patch ./match-log.patch ./no-password-change.patch ];
  cmakeFlags = (o.cmakeFlags or [ ]) ++ [
    "-DWITH_SERVER=1"
    "-DWITH_CLIENT=0"
    "-DWITH_ORACLE=0"
    "-DWITH_DBCONVERTER=0"
    "-DTEST=0"
  ];
  meta = o.meta // { mainProgram = "servatrice"; };
})
