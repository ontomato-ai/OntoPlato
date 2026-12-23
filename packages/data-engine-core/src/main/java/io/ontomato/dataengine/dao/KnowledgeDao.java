package io.ontomato.dataengine.dao;

import com.alibaba.fastjson2.JSON;
import com.pgvector.PGvector;
import io.ontomato.dataengine.service.KnowledgeService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.ai.EmbeddingService;
import io.ontomato.dataengine.service.vector.VectorRetrievalGate;
import io.ontomato.dataengine.dao.VectorRebuildStateDao;
import jakarta.annotation.PostConstruct;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import java.sql.Timestamp;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;

@Slf4j
@Component("knowledgeDao")
public class KnowledgeDao extends BaseDao {

    private static final java.util.regex.Pattern PLATFORM_SEMANTIC_ID = java.util.regex.Pattern.compile("[A-Za-z0-9_-]{1,160}");

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private EmbeddingService embeddingService;

    @Autowired
    private VectorRetrievalGate retrievalGate;

    @Autowired
    private VectorRebuildStateDao vectorRebuildStateDao;

    private static final String TABLE_NAME = "knowledgeindex";
    public static final int TITLE_MAX_LENGTH = 500;

    private static final String COLUMNS = "knowledge_id, knowledge_title, knowledge_text, knowledge_tags, creator_type, status, modify_time, domain_id";

    @PostConstruct
    public void initIndex() {
        try {
            jdbcTemplate.execute("CREATE EXTENSION IF NOT EXISTS vector");
        } catch (Exception e) {
            log.warn(">>>Cannot create pgvector extension: {}", e.getMessage());
        }
        jdbcTemplate.execute(
                "CREATE TABLE IF NOT EXISTS " + TABLE_NAME + " ("
                        + "knowledge_id VARCHAR(64) PRIMARY KEY, "
                        + "knowledge_title VARCHAR(500), "
                        + "knowledge_text TEXT, "
                        + "knowledge_tags TEXT, "
                        + "creator_type INTEGER DEFAULT 0, "
                        + "status INTEGER DEFAULT 0, "
                        + "modify_time TIMESTAMP, "
                        + "domain_id VARCHAR(64), "
                        + "knowledge_vector vector"
                        + ")");
        jdbcTemplate.execute("CREATE INDEX IF NOT EXISTS idx_" + TABLE_NAME + "_domain_id ON " + TABLE_NAME + "(domain_id)");
        jdbcTemplate.execute("CREATE INDEX IF NOT EXISTS idx_" + TABLE_NAME + "_status ON " + TABLE_NAME + "(status)");
    }

    public List<KnowledgeEntity> findKnowledge(String question, int maxResult, String domainId) {
        return retrievalGate.read(domainId, () -> searchKnowledge(question, maxResult, domainId));
    }

    /**
     * Materialize the domain- and dimension-scoped rows before computing vector distance so the
     * planner can never evaluate {@code <->} against vectors stored for another domain.
     */
    static String searchSql() {
        return "WITH scoped AS MATERIALIZED ("
                + "SELECT " + COLUMNS + ", knowledge_vector FROM " + TABLE_NAME
                + " WHERE status = 1 AND domain_id = ? AND knowledge_vector IS NOT NULL AND vector_dims(knowledge_vector) = ?"
                + ") "
                + "SELECT " + COLUMNS + " FROM scoped ORDER BY knowledge_vector <-> ?::vector LIMIT ?";
    }

    /** Runs inside the read boundary: the query vector and the rows belong to one generation. */
    private List<KnowledgeEntity> searchKnowledge(String question, int maxResult, String domainId) {
        List<KnowledgeEntity> knowledgeEntities = new ArrayList<>();
        if (domainId == null || domainId.trim().isEmpty()) {
            return knowledgeEntities;
        }
        float[] findVector = null;
        String queryString = "";
        try {
            float[] embeddingResponse = embeddingService.embedding(question, domainId);
            findVector = embeddingResponse;

            queryString = searchSql();
            PGvector pgVector = new PGvector(findVector);

            knowledgeEntities = jdbcTemplate.query(queryString,
                    (rs, rowNum) -> mapRow(rs), domainId, findVector.length, pgVector, maxResult);

            for (KnowledgeEntity e : knowledgeEntities) {
                log.info(">>>Get business knowledge from the vector store:{} ", e.getKnowledgeTitle());
            }
        } catch (Exception exp) {
            if (findVector == null) {
                log.error("Vector query error:{},question:{},findVector length={},queryString:\n{}", exp.getMessage(), question, 0, queryString);
            } else {
                log.error("Vector query error:{},question:{},findVector length={},queryString:\n{}", exp.getMessage(), question, findVector.length, queryString);
            }
        }
        return knowledgeEntities;
    }

    public List<KnowledgeEntity> getAllKnowledge(String domainId) {
        List<KnowledgeEntity> knowledgeEntities = new ArrayList<>();
        try {
            knowledgeEntities = jdbcTemplate.query(
                    "SELECT " + COLUMNS + " FROM " + TABLE_NAME + " WHERE domain_id = ?",
                    (rs, rowNum) -> mapRow(rs), domainId);
        } catch (Exception exp) {
            log.error("matchAllQuery error:{}", exp.getMessage());
        }
        return knowledgeEntities;
    }

    public List<Integer> approvalStatuses(String domainId, List<String> ids) {
        var statuses = jdbcTemplate.query(
                "SELECT knowledge_id, status FROM " + TABLE_NAME + " WHERE domain_id = ? AND knowledge_id = ANY(?)",
                statement -> {
                    statement.setString(1, domainId);
                    statement.setArray(2, statement.getConnection().createArrayOf("varchar", ids.toArray()));
                }, rs -> {
                    Map<String, Integer> byId = new HashMap<>();
                    while (rs.next()) byId.put(rs.getString("knowledge_id"), rs.getInt("status"));
                    return byId;
                });
        return ids.stream().map(statuses::get).toList();
    }

    public boolean exists(String knowledgeId) {
        return Boolean.TRUE.equals(jdbcTemplate.queryForObject(
                "SELECT EXISTS(SELECT 1 FROM " + TABLE_NAME + " WHERE knowledge_id = ?)",
                Boolean.class, knowledgeId));
    }

    public void insertKnowledge(String knowledgeid, String domainId,
                                String knowledgeTitle, String knowledgeText,
                                List<String> knowledgeTags, int creatorType, int status,
                                Date modifyTime) {
        Timestamp modifyTimestamp = modifyTime != null
                ? new Timestamp(modifyTime.getTime())
                : new Timestamp(System.currentTimeMillis());

        int saved = retrievalGate.write(domainId, () -> {
            float[] embededVector = embeddingService.embedding(knowledgeText, domainId);
            return writeKnowledge(knowledgeid, domainId, knowledgeTitle, knowledgeText,
                    knowledgeTags, creatorType, status, modifyTimestamp, new PGvector(embededVector));
        });
        if (saved == 0) {
            throw new OwnerRefusal("KNOWLEDGE_UNAVAILABLE", "Business knowledge not found in the current domain");
        }
    }

    /**
     * Writes a packaged entry with its stored timestamp and vector through the shared write core,
     * without calling embeddings or re-entering retrievalGate under the package import table lock.
     */
    public void insertDomainConfig(String knowledgeId, String domainId,
                                   String knowledgeTitle, String knowledgeText,
                                   List<String> knowledgeTags, int creatorType, int status,
                                   Timestamp modifyTime, String vector) {
        int saved = writeKnowledge(knowledgeId, domainId, knowledgeTitle, knowledgeText,
                knowledgeTags, creatorType, status, modifyTime, vector);
        if (saved == 0) {
            throw new IllegalArgumentException("knowledge_id '" + knowledgeId + "' belongs to another domain");
        }
    }

    /** Replace one platform-owned namespace and leave every user-authored row untouched. */
    public int replacePlatformSemantics(String domainId, String source, List<KnowledgeService.PlatformSemantic> assets) {
        return retrievalGate.write(domainId, () -> {
            jdbcTemplate.execute("SELECT pg_advisory_xact_lock(hashtextextended('" +
                    (domainId + ":" + source).replace("'", "''") + "', 0))");
            List<PreparedSemantic> prepared = new ArrayList<>();
            Set<String> retained = new HashSet<>();
            for (KnowledgeService.PlatformSemantic asset : assets) {
                if (asset == null || asset.id() == null || !PLATFORM_SEMANTIC_ID.matcher(asset.id()).matches()
                        || asset.type() == null || !Set.of("term", "rule").contains(asset.type())
                        || asset.title() == null || asset.title().isBlank() || asset.text() == null || asset.text().isBlank()) {
                    throw new IllegalArgumentException("Invalid platform semantic asset");
                }
                String id = platformSemanticId(domainId, source, asset.id());
                retained.add(id);
                String text = asset.text().trim();
                prepared.add(new PreparedSemantic(id, asset.title().trim(), text, asset.type(),
                        new PGvector(embeddingService.embedding(text, domainId))));
            }
            int written = 0;
            for (PreparedSemantic item : prepared) {
                written += writeKnowledge(item.id(), domainId, item.title(), item.text(),
                        List.of("platform_semantic", "platform_semantic_owner:" + source, item.type(), source), 0, 1,
                        new Timestamp(System.currentTimeMillis()), item.vector());
            }
            String ownerTag = "platform_semantic_owner:" + source;
            if (retained.isEmpty()) {
                jdbcTemplate.update("DELETE FROM " + TABLE_NAME + " WHERE domain_id = ? AND knowledge_tags LIKE ?", domainId, "%\"" + ownerTag + "\"%");
            } else {
                jdbcTemplate.update("DELETE FROM " + TABLE_NAME + " WHERE domain_id = ? AND knowledge_tags LIKE ? AND knowledge_id NOT IN (" +
                        String.join(",", java.util.Collections.nCopies(retained.size(), "?")) + ")",
                        concat(new Object[]{domainId, "%\"" + ownerTag + "\"%"}, retained.toArray()).toArray());
            }
            // Once the final owned row is gone, clear the project's vector capability record too.
            if (retained.isEmpty()) vectorRebuildStateDao.deleteIfEmpty(domainId);
            return written;
        });
    }

    private static String platformSemanticId(String domainId, String source, String assetId) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(
                    (domainId.length() + ":" + domainId + source.length() + ":" + source + assetId.length() + ":" + assetId)
                            .getBytes(StandardCharsets.UTF_8));
            StringBuilder hex = new StringBuilder("ps_");
            for (byte b : digest) hex.append(String.format("%02x", b));
            return hex.substring(0, 64);
        } catch (Exception e) { throw new IllegalStateException("Unable to derive semantic id", e); }
    }

    private record PreparedSemantic(String id, String title, String text, String type, PGvector vector) {}

    private static List<Object> concat(Object[] head, Object[] tail) {
        List<Object> result = new ArrayList<>(head.length + tail.length);
        result.addAll(Arrays.asList(head)); result.addAll(Arrays.asList(tail)); return result;
    }

    private int writeKnowledge(String knowledgeId, String domainId,
                               String knowledgeTitle, String knowledgeText,
                               List<String> knowledgeTags, int creatorType, int status,
                               Timestamp modifyTimestamp, Object vector) {
        String tagsJson = (knowledgeTags != null && !knowledgeTags.isEmpty())
                ? JSON.toJSONString(knowledgeTags) : "[]";
        return jdbcTemplate.update(
                "INSERT INTO " + TABLE_NAME + " (" + COLUMNS + ", knowledge_vector) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?::vector) "
                        + "ON CONFLICT (knowledge_id) DO UPDATE SET knowledge_title = EXCLUDED.knowledge_title, "
                        + "knowledge_text = EXCLUDED.knowledge_text, knowledge_tags = EXCLUDED.knowledge_tags, "
                        + "creator_type = EXCLUDED.creator_type, status = EXCLUDED.status, "
                        + "modify_time = EXCLUDED.modify_time, "
                        + "knowledge_vector = EXCLUDED.knowledge_vector WHERE " + TABLE_NAME + ".domain_id = EXCLUDED.domain_id",
                knowledgeId, knowledgeTitle, knowledgeText, tagsJson, creatorType, status,
                modifyTimestamp, domainId, vector);
    }

    public void requireKnowledgeInDomain(String knowledgeid, String domainId) {
        int count = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM " + TABLE_NAME + " WHERE knowledge_id = ? AND domain_id = ?",
                Integer.class, knowledgeid, domainId);
        if (count == 0) {
            throw new OwnerRefusal("KNOWLEDGE_UNAVAILABLE", "Business knowledge not found in the current domain");
        }
    }

    public void deleteKnowledge(String knowledgeid, String domainId) {
        int deleted = jdbcTemplate.update(
                "DELETE FROM " + TABLE_NAME + " WHERE knowledge_id = ? AND domain_id = ?", knowledgeid, domainId);
        if (deleted == 0) {
            throw new OwnerRefusal("KNOWLEDGE_UNAVAILABLE", "Business knowledge not found in the current domain");
        }
    }

    public int countDomainRows(String domainId) {
        return jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM " + TABLE_NAME + " WHERE domain_id = ?", Integer.class, domainId);
    }

    public int countDomainPending(String domainId) {
        return jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM " + TABLE_NAME + " WHERE domain_id = ? AND knowledge_vector IS NULL",
                Integer.class, domainId);
    }

    public List<VectorRebuildItem> listDomainPending(String domainId) {
        return jdbcTemplate.query(
                "SELECT knowledge_id, knowledge_text FROM " + TABLE_NAME + " WHERE domain_id = ? AND knowledge_vector IS NULL",
                (rs, rowNum) -> new VectorRebuildItem(rs.getString("knowledge_id"), rs.getString("knowledge_text")),
                domainId);
    }

    public void clearDomainVectors(String domainId) {
        jdbcTemplate.update("UPDATE " + TABLE_NAME + " SET knowledge_vector = NULL WHERE domain_id = ?", domainId);
    }

    /** Fill a pending row only: a row written meanwhile keeps the vector of its newer content. */
    public void fillDomainVector(String knowledgeId, float[] vector) {
        jdbcTemplate.update("UPDATE " + TABLE_NAME + " SET knowledge_vector = ?::vector WHERE knowledge_id = ? AND knowledge_vector IS NULL",
                new PGvector(vector), knowledgeId);
    }

    private KnowledgeEntity mapRow(java.sql.ResultSet rs) throws java.sql.SQLException {
        KnowledgeEntity entity = new KnowledgeEntity();
        entity.setKnowledgeID(rs.getString("knowledge_id"));
        entity.setKnowledgeTitle(rs.getString("knowledge_title"));
        entity.setKnowledgeText(rs.getString("knowledge_text"));

        String tagsStr = rs.getString("knowledge_tags");
        if (tagsStr != null && !tagsStr.isEmpty()) {
            entity.setKnowledgeTags(JSON.parseArray(tagsStr, String.class));
        } else {
            entity.setKnowledgeTags(new ArrayList<>());
        }

        entity.setCreatorType(rs.getInt("creator_type"));
        entity.setStatus(rs.getInt("status"));

        Timestamp ts = rs.getTimestamp("modify_time");
        if (ts != null) {
            entity.setModifyTime(new Date(ts.getTime()));
        }
        return entity;
    }

}
