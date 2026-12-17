-- Copies of three tables that the write role may change. sakila stays untouched.
create database sandbox;

create table sandbox.customer like sakila.customer;
create table sandbox.rental like sakila.rental;
create table sandbox.payment like sakila.payment;

insert into sandbox.customer select * from sakila.customer;
insert into sandbox.rental select * from sakila.rental;
insert into sandbox.payment select * from sakila.payment;

-- LIKE skips foreign keys. The cascade gives the write preview something to warn about.
alter table sandbox.rental add foreign key (customer_id) references sandbox.customer (customer_id);
alter table sandbox.payment add foreign key (customer_id) references sandbox.customer (customer_id);
alter table sandbox.payment add foreign key (rental_id) references sandbox.rental (rental_id) on delete cascade;
