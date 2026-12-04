package xiaozhi.modules.knowledge.controller;

import cn.hutool.json.JSONObject;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import org.junit.jupiter.api.Test;
import xiaozhi.common.exception.ErrorCode;
import xiaozhi.common.exception.RenException;
import xiaozhi.common.utils.MessageUtils;
import xiaozhi.modules.knowledge.dto.KnowledgeBaseDTO;
import xiaozhi.modules.knowledge.dto.document.RetrievalDTO;
import xiaozhi.modules.knowledge.service.KnowledgeBaseService;
import xiaozhi.modules.knowledge.service.KnowledgeFilesService;
import xiaozhi.modules.model.entity.ModelConfigEntity;
import xiaozhi.modules.security.user.SecurityUser;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class KnowledgeBoundaryTest {
    @Test
    void normalModelOptionsSerializeOnlyDisplayFields() throws Exception {
        var model = new ModelConfigEntity();
        model.setId("model-a");
        model.setModelName("RAGFlow");
        model.setConfigJson(new JSONObject().set("api_key","fixture-secret").set("base_url","http://127.0.0.1"));
        var service = mock(KnowledgeBaseService.class);
        when(service.getRAGModels()).thenReturn(List.of(model));
        var result = new KnowledgeBaseController(service, null).getRAGModels();
        var payload = new ObjectMapper().valueToTree(result.getData());
        assertEquals(2,payload.get(0).size());
        assertEquals("model-a",payload.get(0).path("id").asText());
        assertEquals("RAGFlow",payload.get(0).path("modelName").asText());
    }

    @Test
    void retrievalRejectsForeignDatasetAndFiltersOutForeignHits() {
        var knowledge = mock(KnowledgeBaseService.class);
        var files = mock(KnowledgeFilesService.class);
        var dataset = new KnowledgeBaseDTO();
        dataset.setCreator(17L);
        when(knowledge.getByDatasetId("own")).thenReturn(dataset);
        var controller = new KnowledgeFilesController(files,knowledge);
        try (var security = mockStatic(SecurityUser.class); var messages = mockStatic(MessageUtils.class)) {
            security.when(SecurityUser::getUserId).thenReturn(17L);
            var foreign = RetrievalDTO.TestReq.builder().datasetIds(List.of("own","foreign")).build();
            assertEquals(ErrorCode.NO_PERMISSION, assertThrows(RenException.class,
                () -> controller.retrievalTest("own",foreign)).getCode());
            verifyNoInteractions(files);

            var request = RetrievalDTO.TestReq.builder().documentIds(List.of("allowed")).question("问题").build();
            when(files.retrievalTest(request)).thenReturn(RetrievalDTO.ResultVO.builder()
                .chunks(List.of(hit("own","allowed"),hit("foreign","secret"),hit("own","unselected")))
                .docAggs(List.of(RetrievalDTO.DocAggVO.builder().docId("secret").docName("隐藏").build()))
                .total(3L).build());
            var result = controller.retrievalTest("own",request).getData();
            assertEquals(List.of("own"),request.getDatasetIds());
            assertEquals(List.of("allowed"),result.getChunks().stream().map(RetrievalDTO.HitVO::getDocumentId).toList());
            assertTrue(result.getDocAggs().isEmpty());
        }
    }

    private RetrievalDTO.HitVO hit(String dataset,String document) {
        return RetrievalDTO.HitVO.builder().datasetId(dataset).documentId(document).build();
    }
}
