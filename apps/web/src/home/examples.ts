export interface Example {
  question: string;
  tables: string[];
  sql: string;
  columns: string[];
  rows: (string | number)[][];
}

/** Recorded on the Pagila sample database on 29 Dec 2026, so the page needs no API and no
 * model. The rows are what these queries return. */
export const EXAMPLES: Example[] = [
  {
    question: "Which 5 categories have the most films?",
    tables: ["film_category", "category"],
    sql: `SELECT c.name AS category, COUNT(*) AS films
FROM film_category AS fc
JOIN category AS c ON c.category_id = fc.category_id
GROUP BY c.name
ORDER BY films DESC, c.name
LIMIT 5`,
    columns: ["category", "films"],
    rows: [
      ["Drama", 152],
      ["Music", 152],
      ["Travel", 151],
      ["Children", 150],
      ["Foreign", 150],
    ],
  },
  {
    question: "What did we earn each month?",
    tables: ["payment"],
    sql: `SELECT DATE_TRUNC('month', p.payment_date)::DATE AS month,
  SUM(p.amount) AS revenue
FROM payment AS p
GROUP BY 1
ORDER BY 1`,
    columns: ["month", "revenue"],
    rows: [
      ["2022-01-01", "3094.78"],
      ["2022-02-01", "10164.97"],
      ["2022-03-01", "11413.86"],
      ["2022-04-01", "10759.52"],
      ["2022-05-01", "11347.28"],
      ["2022-06-01", "10923.45"],
      ["2022-07-01", "9712.65"],
    ],
  },
  {
    question: "Which films are rented most often?",
    tables: ["rental", "inventory", "film"],
    sql: `SELECT f.title, COUNT(*) AS rentals
FROM rental AS r
JOIN inventory AS i ON i.inventory_id = r.inventory_id
JOIN film AS f ON f.film_id = i.film_id
GROUP BY f.film_id, f.title
ORDER BY rentals DESC, f.title
LIMIT 5`,
    columns: ["title", "rentals"],
    rows: [
      ["BUCKET BROTHERHOOD", 34],
      ["ROCKETEER MOTHER", 33],
      ["FORWARD TEMPLE", 32],
      ["GRIT CLOCKWORK", 32],
      ["JUGGLER HARDLY", 32],
    ],
  },
];
