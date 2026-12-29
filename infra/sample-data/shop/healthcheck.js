// Healthy means writable. On the first start this also creates the one-member replica set, which
// needs the server running with its final settings, so the init scripts can't do it.
const admin = db.getSiblingDB("admin");
admin.auth("admin", process.env.MONGO_INITDB_ROOT_PASSWORD);

const NOT_YET_INITIALIZED = 94;
try {
  rs.status();
} catch (error) {
  if (error.code !== NOT_YET_INITIALIZED) throw error;
  rs.initiate({ _id: "rs0", members: [{ _id: 0, host: "mongo:27017" }] });
}
quit(db.hello().isWritablePrimary ? 0 : 1);
