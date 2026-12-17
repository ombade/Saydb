-- Short comments like a real team would leave, so ingestion has something to read.
comment on table public.customer is 'People with a rental account at one of the stores.';
comment on column public.customer.activebool is 'Account is open. Closed accounts keep their history.';
comment on column public.customer.active is 'Legacy flag from the old system. Use activebool.';
comment on table public.rental is 'One row per disc rented out.';
comment on column public.rental.return_date is 'Null while the disc is still out.';
comment on table public.payment is 'Money taken from customers. Partitioned by month on payment_date.';
comment on column public.payment.amount is 'US dollars, tax included.';
comment on table public.inventory is 'One row per physical disc held by a store.';
comment on column public.film.rental_duration is 'Days a customer may keep the film before it is late.';
comment on column public.film.rental_rate is 'Price in US dollars for one rental period.';
comment on column public.film.replacement_cost is 'Charged when a disc is lost or damaged.';
