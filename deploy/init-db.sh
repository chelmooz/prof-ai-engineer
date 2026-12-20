#!/usr/bin/env bash
# init-db.sh — Initialisation PostgreSQL pour Prof IA Engineer
# Exécuté au premier démarrage du conteneur pgvector/pgvector:pg16
# Crée les extensions, l'utilisateur applicatif et la table rag_chunks

set -euo pipefail

# Configuration par défaut (surchargeable via variables d'environnement)
POSTGRES_DB="${POSTGRES_DB:-prof_ai_engineer}"
POSTGRES_USER="${POSTGRES_USER:-user}"
POSTGRES_PASSWORD="${POSTGRES_PASSWORD}"

echo "=== Prof IA Engineer Database Initialization ==="
echo "Database: ${POSTGRES_DB}"
echo "User: ${POSTGRES_USER}"

# Attendre que PostgreSQL soit prêt
until pg_isready -U postgres -d postgres >/dev/null 2>&1; do
    echo "Waiting for PostgreSQL..."
    sleep 2
done

# Créer l'utilisateur applicatif s'il n'existe pas
psql -v ON_ERROR_STOP=1 -U postgres -d postgres <<-EOSQL
    DO \$\$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${POSTGRES_USER}') THEN
            CREATE ROLE ${POSTGRES_USER} WITH LOGIN PASSWORD '${POSTGRES_PASSWORD}';
            GRANT ALL PRIVILEGES ON DATABASE ${POSTGRES_DB} TO ${POSTGRES_USER};
        END IF;
    END
    \$\$;
EOSQL

# Créer la base de données si elle n'existe pas
psql -v ON_ERROR_STOP=1 -U postgres -d postgres <<-EOSQL
    SELECT 'CREATE DATABASE ${POSTGRES_DB}' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = '${POSTGRES_DB}')\gexec
EOSQL

# Activer les extensions et créer le schéma dans la base cible
psql -v ON_ERROR_STOP=1 -U postgres -d "${POSTGRES_DB}" <<-EOSQL
    -- Extensions requises
    CREATE EXTENSION IF NOT EXISTS vector;
    CREATE EXTENSION IF NOT EXISTS pg_trgm;
    CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

    -- Droits pour l'utilisateur applicatif
    GRANT ALL ON SCHEMA public TO ${POSTGRES_USER};
    GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO ${POSTGRES_USER};
    GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO ${POSTGRES_USER};
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO ${POSTGRES_USER};
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO ${POSTGRES_USER};

    -- Table rag_chunks (schéma v1.5 - pgvector HNSW + FTS)
    CREATE TABLE IF NOT EXISTS rag_chunks (
        id              BIGSERIAL PRIMARY KEY,
        file_id         TEXT NOT NULL,
        filename        TEXT NOT NULL,
        chunk_index     INTEGER NOT NULL,
        content         TEXT NOT NULL,
        metadata        JSONB DEFAULT '{}'::jsonb,
        embedding       VECTOR(1024),
        created_at      TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
        content_tsv     TSVECTOR GENERATED ALWAYS AS (to_tsvector('simple'::regconfig, content)) STORED
    );

    -- Index HNSW pour recherche vectorielle (cosinus)
    CREATE INDEX IF NOT EXISTS idx_rag_embedding_hnsw
        ON rag_chunks USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64);

    -- Index GIN pour recherche full-text (FTS)
    CREATE INDEX IF NOT EXISTS idx_rag_content_tsv
        ON rag_chunks USING gin (content_tsv);

    -- NOTE v1.5 : l'index idx_rag_metier ((metadata->>'metier')) est SUPPRIMÉ.
    -- L'axe « métier » (TSSR/AIS/DevOps) était mesuré faux : absent sur 71 %
    -- des fichiers, et en contradiction avec `source` dans 64 % des cas où il
    -- était présent. La pertinence vient du score de retrieval et du Quality
    -- Gate, pas d'une étiquette posée à l'ingestion.

    -- Index pour lookup par fichier
    CREATE INDEX IF NOT EXISTS idx_rag_file_id
        ON rag_chunks (file_id);

    -- Contrainte d'unicité : un chunk par (file_id, chunk_index)
    DO \$\$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint
            WHERE conname = 'rag_chunks_file_chunk_unique'
        ) THEN
            ALTER TABLE rag_chunks
                ADD CONSTRAINT rag_chunks_file_chunk_unique
                UNIQUE (file_id, chunk_index);
        END IF;
    END
    \$\$;

    -- Vérification
    SELECT 'Schema initialized successfully' AS status;
EOSQL

echo "=== Database initialization complete ==="