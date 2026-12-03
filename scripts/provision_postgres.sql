\set ON_ERROR_STOP on

-- Run once as a PostgreSQL administrator, only after confirming that both the
-- role and database do not already exist. This script does not alter existing
-- roles, databases, or data.
CREATE ROLE jugnuartsadmin
    LOGIN
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOREPLICATION;

CREATE DATABASE jugnuarts OWNER jugnuartsadmin;
