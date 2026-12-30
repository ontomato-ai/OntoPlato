package io.ontomato.dataengine.service.impl;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.AuditLog;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.dao.KnowledgeDao;
import io.ontomato.dataengine.dao.KnowledgeEntity;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.KnowledgeService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.PanelFormFields;
import java.sql.Timestamp;
import java.util.*;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class KnowledgeServiceImpl implements KnowledgeService {

  @Autowired private BusinessConfigService businessConfigService;

  @Autowired private LangService langService;

  @Autowired private KnowledgeDao knowledgeDao;

  @Autowired private AuditLogDao auditLogDao;

  @Override
  @Transactional
  public int replacePlatformSemantics(String domainId, int projectId, List<PlatformSemantic> assets) {
      if (domainId == null || domainId.isBlank() || projectId <= 0) {
          throw new IllegalArgumentException("A platform domain and project are required");
      }
       List<PlatformSemantic> safe = assets == null ? List.of() : List.copyOf(assets);
       if (safe.stream().anyMatch(item -> item == null || item.id() == null || item.id().isBlank()
               || item.type() == null || !Set.of("term", "rule").contains(item.type())
               || item.title() == null || item.title().isBlank() || item.text() == null || item.text().isBlank()))
           throw new IllegalArgumentException("Invalid platform semantic asset");
      return knowledgeDao.replacePlatformSemantics(domainId, "datagov-project-" + projectId, safe);
  }



  @Override
    public String findKnowledge(String question, int pMaxResult, String domainId) {

        int maxResult = businessConfigService.get(domainId).getKnowledgeMaxResult() ;
        if(pMaxResult > 0){
            maxResult = pMaxResult;
        }
        StringBuffer sbKnowledge = new StringBuffer();
        List<KnowledgeEntity> listKnowledgeEntity =  knowledgeDao.findKnowledge(question, maxResult, domainId);
        sbKnowledge.append("### **Business knowledge**\n");
        for (int i = 0; i < listKnowledgeEntity.size(); i++) {
            sbKnowledge.append((i + 1) + ".  " + listKnowledgeEntity.get(i).getKnowledgeText() + "\n");
        }
        sbKnowledge.append("\n");
        return sbKnowledge.toString();
    }

  @Override
    public String addBussinessKnowledge(String knowledgeID, String knowledgeTitle, String bk,int status,List<String> listknowledgeTags, User user) {
        KnowledgeEntity knowledgeEntity = new KnowledgeEntity();
        String knowledgeid = knowledgeID == null || "".equals(knowledgeID.trim()) ? ("knowledge_" + UUID.randomUUID().toString()) : knowledgeID.trim();
        knowledgeEntity.setKnowledgeID(knowledgeid);
        knowledgeEntity.setModifyTime(new Date());
        if(knowledgeTitle == null || knowledgeTitle.isEmpty()){
            knowledgeEntity.setKnowledgeTitle("业务知识" + knowledgeid);
        } else {
            knowledgeEntity.setKnowledgeTitle(knowledgeTitle);
        }

        knowledgeEntity.setKnowledgeText(bk);
        knowledgeEntity.setStatus(status);
        knowledgeEntity.setKnowledgeTags(listknowledgeTags);
        validateStoredTitle(knowledgeEntity.getKnowledgeTitle(), user);
        validateStoredEnums(knowledgeEntity);

        knowledgeDao.insertKnowledge(knowledgeEntity.getKnowledgeID(),
                user.getDomainId(),
                knowledgeEntity.getKnowledgeTitle(),
                knowledgeEntity.getKnowledgeText(),
                knowledgeEntity.getKnowledgeTags(),
                knowledgeEntity.getCreatorType(),
                knowledgeEntity.getStatus(),
                knowledgeEntity.getModifyTime());
        
        AuditLog auditLog = new AuditLog();
        auditLog.setId(UUID.randomUUID().toString());
        auditLog.setBussiness(AuditLog.BUSSINESS_BKNOWLEDGE);
        auditLog.setByAi(false);
        auditLog.setUserId(user.getId());
        auditLog.setUserName(user.getUserName());
        auditLog.setOperation(AuditLog.OPERATION_ADD);
        BusinessConfig businessConfig = businessConfigService.get(user.getDomainId());
		String sysLang = businessConfig.getLang();
        auditLog.setDescription(langService.get(sysLang, "AuditLog.businessKnowledge.add") + ": " + knowledgeEntity.getKnowledgeTitle());
        auditLog.setParamter(JSONObject.toJSONString(knowledgeEntity));
        auditLog.setOperateTime(System.currentTimeMillis());
        auditLogDao.save(auditLog, user.getDomainId());
        return knowledgeEntity.getKnowledgeID();
    }

  @Override
    public void delBussinessKnowledge(String knowledgeID, User user) {
        knowledgeDao.deleteKnowledge(knowledgeID, user.getDomainId());
        
        if (user != null) {
        	AuditLog auditLog = new AuditLog();
            auditLog.setId(UUID.randomUUID().toString());
            auditLog.setBussiness(AuditLog.BUSSINESS_BKNOWLEDGE);
            auditLog.setByAi(false);
            auditLog.setUserId(user.getId());
            auditLog.setUserName(user.getUserName());
            auditLog.setOperation(AuditLog.OPERATION_DEL);
            BusinessConfig businessConfig = businessConfigService.get(user.getDomainId());
    		String sysLang = businessConfig.getLang();
            auditLog.setDescription(langService.get(sysLang, "AuditLog.businessKnowledge.del") + ": " + knowledgeID);
            auditLog.setParamter(knowledgeID);
            auditLog.setOperateTime(System.currentTimeMillis());
            auditLogDao.save(auditLog, user.getDomainId());
        }
    }

  @Override
    public void editBussinessKnowledge(String knowledgeID, String knowledgeTitle, String bk,int status,List<String> listknowledgeTags, User user) {
            knowledgeDao.requireKnowledgeInDomain(knowledgeID, user.getDomainId());
            KnowledgeEntity knowledgeEntity = new KnowledgeEntity();
            knowledgeEntity.setKnowledgeID(knowledgeID);
            knowledgeEntity.setKnowledgeTitle(knowledgeTitle);
            knowledgeEntity.setKnowledgeText(bk);
            knowledgeEntity.setStatus(status);
            knowledgeEntity.setCreatorType(1); //User edit
            knowledgeEntity.setModifyTime(new Date());
            knowledgeEntity.setKnowledgeTags(listknowledgeTags);
            validateStoredTitle(knowledgeEntity.getKnowledgeTitle(), user);
            validateStoredEnums(knowledgeEntity);

            knowledgeDao.insertKnowledge(knowledgeEntity.getKnowledgeID(),
                    user.getDomainId(),
                    knowledgeEntity.getKnowledgeTitle(),
                    knowledgeEntity.getKnowledgeText(),
                    knowledgeEntity.getKnowledgeTags(),
                    knowledgeEntity.getCreatorType(),
                    knowledgeEntity.getStatus(),
                    knowledgeEntity.getModifyTime());
            
            AuditLog auditLog = new AuditLog();
            auditLog.setId(UUID.randomUUID().toString());
            auditLog.setBussiness(AuditLog.BUSSINESS_BKNOWLEDGE);
            auditLog.setByAi(false);
            auditLog.setUserId(user.getId());
            auditLog.setUserName(user.getUserName());
            auditLog.setOperation(AuditLog.OPERATION_UPD);
            BusinessConfig businessConfig = businessConfigService.get(user.getDomainId());
    		String sysLang = businessConfig.getLang();
            auditLog.setDescription(langService.get(sysLang, "AuditLog.businessKnowledge.upd") + ": " + knowledgeEntity.getKnowledgeTitle());
            auditLog.setParamter(JSONObject.toJSONString(knowledgeEntity));
            auditLog.setOperateTime(System.currentTimeMillis());
            auditLogDao.save(auditLog, user.getDomainId());
    }

  @Override
    public KnowledgeEntity insertDomainConfig(KnowledgeEntity knowledge, String domainId,
                                              Timestamp modifyTime, String vector) {
        validateStoredEnums(knowledge);
        if (knowledgeDao.exists(knowledge.getKnowledgeID())) {
            throw new OwnerRefusal("KNOWLEDGE_ID_IN_USE",
                    "knowledge_id '" + knowledge.getKnowledgeID() + "' is already in use");
        }
        knowledgeDao.insertDomainConfig(
                knowledge.getKnowledgeID(),
                domainId,
                knowledge.getKnowledgeTitle(),
                knowledge.getKnowledgeText(),
                knowledge.getKnowledgeTags(),
                knowledge.getCreatorType(),
                knowledge.getStatus(),
                modifyTime,
                vector);
        return knowledge;
    }

    private void validateStoredTitle(String title, User user) {
        BusinessConfig config = businessConfigService == null || user == null ? null : businessConfigService.get(user.getDomainId());
        String lang = config == null || config.getLang() == null ? "en" : config.getLang();
        PanelFormFields.requireMaxLength(
                title, KnowledgeDao.TITLE_MAX_LENGTH, "KNOWLEDGE_TITLE_TOO_LONG", "/knowledgeTitle", langService, lang);
    }

    private static void validateStoredEnums(KnowledgeEntity entry) {
        int status = entry.getStatus();
        if (status != 0 && status != 1) {
            throw new OwnerRefusal("KNOWLEDGE_STATUS_INVALID",
                    "status: expected 0 or 1, got " + status);
        }
        int creatorType = entry.getCreatorType();
        if (creatorType != 0 && creatorType != 1) {
            throw new OwnerRefusal("KNOWLEDGE_CREATOR_TYPE_INVALID",
                    "creator_type: expected 0 or 1, got " + creatorType);
        }
    }

  @Override
    public Map<String,KnowledgeEntity> getBussinessKnowledge(String domainId) {

        List<KnowledgeEntity> knowledgeEntityList = knowledgeDao.getAllKnowledge(domainId);
        Map<String,KnowledgeEntity> bussinessKnowledges = new HashMap<>();
        for(KnowledgeEntity knowledgeEntity : knowledgeEntityList){
            bussinessKnowledges.put(knowledgeEntity.getKnowledgeID(), knowledgeEntity);
        }

        return bussinessKnowledges;
    }

    @Override
    public int countBusinessKnowledge(String domainId) {
        return knowledgeDao.countDomainRows(domainId);
    }

    @Override
    public List<Integer> approvalStatuses(String domainId, List<String> ids) {
        return knowledgeDao.approvalStatuses(domainId, ids);
    }

  @Override
    public String getBussinessKnowledgeMarkdown(String domainId){
        List<KnowledgeEntity> knowledgeEntityList = knowledgeDao.getAllKnowledge(domainId);
        StringBuffer sbBussinessKnowledge = new StringBuffer();

        if(knowledgeEntityList!=null && knowledgeEntityList.size()>0){
            sbBussinessKnowledge.append("## **Business knowledge**\n");
            for (int i=0;i<knowledgeEntityList.size();i++) {
                KnowledgeEntity knowledgeEntity = knowledgeEntityList.get(i);
                sbBussinessKnowledge.append((i + 1) + ".  " + knowledgeEntity.getKnowledgeText() + "\n");
            }
            sbBussinessKnowledge.append("\n");
        }

        return sbBussinessKnowledge.toString();
    }
}
