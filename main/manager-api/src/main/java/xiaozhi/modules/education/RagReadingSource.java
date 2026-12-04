package xiaozhi.modules.education;

import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import xiaozhi.common.exception.ErrorCode;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.knowledge.dto.KnowledgeBaseDTO;
import xiaozhi.modules.knowledge.dto.document.RetrievalDTO;
import xiaozhi.modules.knowledge.rag.KnowledgeBaseAdapter;
import xiaozhi.modules.knowledge.rag.KnowledgeBaseAdapterFactory;
import xiaozhi.modules.knowledge.service.KnowledgeBaseService;
import xiaozhi.modules.security.user.SecurityUser;

@Service
@RequiredArgsConstructor
class RagReadingSource {
    private static final int MAX_BYTES = 5 * 1024 * 1024;
    private final KnowledgeBaseService knowledge;

    record Origin(String datasetId, String documentId, String datasetName, String documentName,
                  String version, Long ownerId, String modelId) {}
    record Original(Origin origin, String title, String author, List<String> paragraphs) {}
    record Reference(int index, String text) {}

    Original loadOwned(String datasetId, String documentId) {
        String id = requireId(documentId);
        var dataset = ownedDataset(datasetId, SecurityUser.getUserId());
        var adapter = adapter(dataset.getDatasetId(), 6);
        var document = adapter.getDocumentById(dataset.getDatasetId(), id);
        if (document == null || !id.equals(document.getId()) ||
            (document.getDatasetId() != null && !dataset.getDatasetId().equals(document.getDatasetId()))
            || "0".equals(document.getStatus())) {
            throw new RenException("这份知识库文档不存在或不可用");
        }
        String name = Objects.toString(document.getName(), "");
        if (!name.toLowerCase(Locale.ROOT).endsWith(".txt")) throw new RenException("请先选择 UTF-8 TXT 原文");
        if (document.getSize() != null && document.getSize() > MAX_BYTES) throw new RenException("原文超过 5 MB");
        byte[] bytes = adapter.downloadDocument(dataset.getDatasetId(), id, MAX_BYTES);
        var paragraphs = EducationBooks.paragraphs(EducationBooks.decodeUtf8(bytes));
        if (paragraphs.isEmpty()) throw new RenException("这份文档没有可阅读的正文");
        String author = document.getMetaFields() == null ? "" :
            Objects.toString(document.getMetaFields().get("author"), "").strip();
        if (author.isBlank()) author = "知识库资料提供者";
        var origin = new Origin(dataset.getDatasetId(), id, dataset.getName(), name, sha256(bytes),
            dataset.getCreator(), dataset.getRagModelId());
        String title = name.substring(0, name.length() - 4).strip();
        return new Original(origin, limit(title.isBlank() ? "知识库文档" : title, 100), limit(author, 100), paragraphs);
    }

    Reference relatedParagraph(Origin origin, List<String> paragraphs, int currentIndex, String question) {
        try {
            var dataset = ownedDataset(origin.datasetId(), origin.ownerId());
            if (!Objects.equals(dataset.getRagModelId(), origin.modelId())) return null;
            var request = RetrievalDTO.TestReq.builder()
                .datasetIds(List.of(origin.datasetId())).documentIds(List.of(origin.documentId()))
                .question(question).page(1).pageSize(3).topK(12).highlight(false).build();
            var result = adapter(origin.datasetId(), 2).retrievalTest(request);
            if (result == null || result.getChunks() == null) return null;
            for (var hit : result.getChunks().stream().limit(3).toList()) {
                if (!origin.datasetId().equals(hit.getDatasetId()) || !origin.documentId().equals(hit.getDocumentId())
                    || hit.getContent() == null || hit.getContent().length() > 8000) continue;
                String fragment = compact(hit.getContent());
                for (int i = 0; i < paragraphs.size(); i++) {
                    if (i == currentIndex) continue;
                    String paragraph = compact(paragraphs.get(i));
                    if (paragraph.length() >= 12 && fragment.contains(paragraph)) {
                        return new Reference(i, paragraphs.get(i));
                    }
                }
            }
        } catch (RuntimeException ignored) {
            // The approved reading snapshot remains available during retrieval failures.
        }
        return null;
    }

    private KnowledgeBaseDTO ownedDataset(String id, Long owner) {
        var dataset = knowledge.getByDatasetId(requireId(id));
        if (owner == null || !owner.equals(dataset.getCreator()) || !id.equals(dataset.getDatasetId())) {
            throw new RenException(ErrorCode.NO_PERMISSION);
        }
        if (Integer.valueOf(0).equals(dataset.getStatus())) throw new RenException("该知识库已停用");
        return dataset;
    }

    private KnowledgeBaseAdapter adapter(String datasetId, int timeoutSeconds) {
        var config = new HashMap<>(knowledge.getRAGConfigByDatasetId(datasetId));
        config.put("timeout", timeoutSeconds);
        return KnowledgeBaseAdapterFactory.getAdapter(Objects.toString(config.get("type"), "ragflow"), config);
    }

    private static String requireId(String id) {
        if (id == null || !id.matches("[A-Za-z0-9_-]{1,64}")) throw new RenException("知识库或文档编号无效");
        return id;
    }

    private static String compact(String value) { return value.replaceAll("\\s+", ""); }

    private static String limit(String value, int max) { return value.substring(0, Math.min(value.length(), max)); }

    static String sha256(byte[] value) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(value));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
