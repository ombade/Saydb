// Same split as the SQL samples: dbsay_read only reads, dbsay_write only touches the sandbox.
const admin = db.getSiblingDB("admin");

admin.createUser({
  user: "dbsay_read",
  pwd: process.env.DBSAY_READ_PASSWORD,
  roles: [
    { role: "read", db: "shop" },
    { role: "read", db: "sandbox" },
  ],
});

// The built-in readWrite role can also drop collections and indexes.
admin.createRole({
  role: "sandbox_writer",
  privileges: [
    {
      resource: { db: "sandbox", collection: "" },
      actions: ["find", "insert", "update", "remove"],
    },
  ],
  roles: [],
});
admin.createUser({
  user: "dbsay_write",
  pwd: process.env.DBSAY_WRITE_PASSWORD,
  roles: ["sandbox_writer"],
});
