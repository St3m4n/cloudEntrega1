#!/bin/bash
# Solo para el entorno local (contenedor gvenzl/oracle-free). Se ejecuta una vez, al crear la base.
# Crea los cuatro esquemas de la aplicación en FREEPDB1 y su tabla de documentos, igual que init-db en RDS.
set -euo pipefail

for schema in CATALOG ORDERS AUDIT REPORT; do
  sqlplus -s "sys/${ORACLE_PASSWORD}@//localhost:1521/FREEPDB1 as sysdba" <<SQL
WHENEVER SQLERROR EXIT FAILURE
CREATE USER P360_${schema} IDENTIFIED BY "${APP_SCHEMA_PASSWORD}";
GRANT CREATE SESSION, CREATE TABLE TO P360_${schema};
ALTER USER P360_${schema} QUOTA 100M ON USERS;
EXIT
SQL
  sqlplus -s "P360_${schema}/\"${APP_SCHEMA_PASSWORD}\"@//localhost:1521/FREEPDB1" <<SQL
WHENEVER SQLERROR EXIT FAILURE
CREATE TABLE p360_documents (
  id VARCHAR2(160 CHAR) PRIMARY KEY,
  kind VARCHAR2(40 CHAR) NOT NULL,
  payload CLOB NOT NULL,
  revision NUMBER(19,0) NOT NULL
);
CREATE INDEX p360_kind_idx ON p360_documents(kind);
EXIT
SQL
  echo "Esquema listo: P360_${schema}"
done
