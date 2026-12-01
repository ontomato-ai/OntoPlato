package io.ontomato.dataengine.dao.sys;

import java.util.Collection;
import java.util.Date;

import io.ontomato.dataengine.core.bean.Condition;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class CSysAgentLog implements Condition {

    private String id;

    private Collection<String> ids;

    private String idEqual;

    private String agentName;

    private Collection<String> agentNames;

    private String agentNameEqual;

    private String originalQuestionId;

    private Collection<String> originalQuestionIds;

    private String originalQuestionIdEqual;

    private String originalQuestion;

    private Collection<String> originalQuestions;

    private String originalQuestionEqual;

    private Date originalStartTime;

    private Collection<Date> originalStartTimes;

    private Date startOriginalStartTime;

    private Date endOriginalStartTime;

    private Date originalEndTime;

    private Collection<Date> originalEndTimes;

    private Date startOriginalEndTime;

    private Date endOriginalEndTime;

    private Date startTime;

    private Collection<Date> startTimes;

    private Date startStartTime;

    private Date endStartTime;

    private Date endTime;

    private Collection<Date> endTimes;

    private Date startEndTime;

    private Date endEndTime;

    private String sessionId;

    private Collection<String> sessionIds;

    private String sessionIdEqual;

    private String question;

    private Collection<String> questions;

    private String questionEqual;

    private String answer;

    private Collection<String> answers;

    private String answerEqual;

    private String finishReason;

    private Collection<String> finishReasons;

    private String finishReasonEqual;

    private Integer totalTokenCount;

    private Collection<Integer> totalTokenCounts;

    private Integer startTotalTokenCount;

    private Integer endTotalTokenCount;

    private Integer inputTokenCount;

    private Collection<Integer> inputTokenCounts;

    private Integer startInputTokenCount;

    private Integer endInputTokenCount;

    private Integer outputTokenCount;

    private Collection<Integer> outputTokenCounts;

    private Integer startOutputTokenCount;

    private Integer endOutputTokenCount;


}
