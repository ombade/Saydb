-- Copies of three tables that the write role may change. public stays untouched.
create schema sandbox;

create table sandbox.customer (like public.customer including all);
create table sandbox.rental (like public.rental including all);
create table sandbox.payment (like public.payment including all);

insert into sandbox.customer select * from public.customer;
insert into sandbox.rental select * from public.rental;
insert into sandbox.payment select * from public.payment;

-- LIKE keeps defaults that point at the sequences in public, so give the copies their own.
do $$
declare
    item record;
begin
    for item in
        select * from (values ('customer', 'customer_id'), ('rental', 'rental_id'), ('payment', 'payment_id')) as t (tbl, col)
    loop
        execute format('create sequence sandbox.%I owned by sandbox.%I.%I', item.tbl || '_seq', item.tbl, item.col);
        execute format('select setval(%L, (select max(%I) from sandbox.%I))', 'sandbox.' || item.tbl || '_seq', item.col, item.tbl);
        execute format('alter table sandbox.%I alter column %I set default nextval(%L)', item.tbl, item.col, 'sandbox.' || item.tbl || '_seq');
    end loop;
end
$$;

-- LIKE skips foreign keys. The cascade gives the write preview (P1-18) something to warn about.
alter table sandbox.rental add foreign key (customer_id) references sandbox.customer (customer_id);
alter table sandbox.payment add foreign key (customer_id) references sandbox.customer (customer_id);
alter table sandbox.payment add foreign key (rental_id) references sandbox.rental (rental_id) on delete cascade;
