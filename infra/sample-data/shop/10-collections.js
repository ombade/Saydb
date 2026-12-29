// What has to exist before the documents: the validator, the time-series collection, the indexes.
const shop = db.getSiblingDB("shop");

shop.createCollection("suppliers", {
  validator: {
    $jsonSchema: {
      bsonType: "object",
      required: ["_id", "name", "country", "tax_id", "active"],
      properties: {
        _id: { bsonType: "int" },
        name: { bsonType: "string", description: "Trading name" },
        country: { bsonType: "string" },
        tax_id: { bsonType: "int", description: "Issued by the supplier's tax office" },
        active: { bsonType: "bool", description: "False once we stop ordering from them" },
        contact: {
          bsonType: "object",
          properties: { name: { bsonType: "string" }, email: { bsonType: "string" } },
        },
      },
    },
  },
});
shop.createCollection("page_views", { timeseries: { timeField: "at", metaField: "meta" } });

for (const name of ["shop", "sandbox"]) {
  const target = db.getSiblingDB(name);
  target.customers.createIndex({ email: 1 }, { unique: true });
  target.orders.createIndex({ customer_id: 1 });
  target.orders.createIndex({ number: 1 }, { unique: true });
  target.orders.createIndex({ placed_at: 1 });
}
shop.products.createIndex({ category: 1 });
shop.products.createIndex({ "variants.sku": 1 }, { unique: true });

shop.createView("open_tickets", "tickets", [{ $match: { status: "open" } }]);
