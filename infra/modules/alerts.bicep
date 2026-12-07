// Week 6: operational alerts, action group and an operations workbook for the Minicode Learning backend.
// Log alerts query the App Insights component (classic table names: requests, traces, exceptions).
param location string

@description('Resource name prefix, e.g. minicode-dev.')
param namePrefix string

param tags object = {}

param appInsightsId string

@description('AI Search service resource ID (throttling metric alert).')
param searchServiceId string

@description('E-mail recipients of the alerts (ops / portal team). Empty = action group without receivers.')
param alertEmails array = []

@description('Severity of the alerts: 1 (error) in prod, 3 (informational) in dev.')
param severity int = 2

@description('API 5xx share (%) that fires the alert.')
param apiErrorRatePercent int = 5

@description('API p95 latency (ms) that fires the alert.')
param apiLatencyP95Ms int = 3000

// Function names of the background (non-API) functions in backend/function_app.py.
var backgroundFunctions = '"ingest_timer", "notification_worker", "subscription_timer", "graph_notifications", "ingest"'

resource actionGroup 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: 'ag-${namePrefix}'
  location: 'global'
  tags: tags
  properties: {
    groupShortName: take(replace('mc${namePrefix}', '-', ''), 12)
    enabled: true
    emailReceivers: [for (email, i) in alertEmails: {
      name: 'email-${i}'
      emailAddress: email
      useCommonAlertSchema: true
    }]
  }
}

var logAlerts = [
  {
    key: 'api-5xx'
    display: 'Search API 5xx rate'
    description: 'More than ${apiErrorRatePercent}% of Search API requests returned 5xx in 15 minutes (min. 10 requests). Check exceptions by correlationId / operation_Id.'
    query: 'requests | where url has "/api/" and url !has "/api/graph/" | summarize total = count(), failed = countif(toint(resultCode) >= 500) | where total >= 10 | extend failedPercent = 100.0 * failed / total'
    measure: 'failedPercent'
    aggregation: 'Maximum'
    threshold: apiErrorRatePercent
    frequency: 'PT5M'
    window: 'PT15M'
  }
  {
    key: 'api-latency'
    display: 'Search API p95 latency'
    description: 'p95 duration of Search API requests above ${apiLatencyP95Ms} ms over 15 minutes. Usually AI Search / Cosmos throttling or Flex Consumption cold starts.'
    query: 'requests | where url has "/api/" and url !has "/api/graph/" and name !in ("manage_enrich", "manage_reindex") | summarize total = count(), p95 = percentile(duration, 95) | where total >= 10'
    measure: 'p95'
    aggregation: 'Maximum'
    threshold: apiLatencyP95Ms
    frequency: 'PT5M'
    window: 'PT15M'
  }
  {
    key: 'function-failures'
    display: 'Function execution failures'
    description: 'Background functions (ingestion timer, notification worker, subscription timer, webhook) failed. See exceptions for the operation_Id.'
    query: 'requests | where success == false and name in (${backgroundFunctions}) | summarize failures = count()'
    measure: 'failures'
    aggregation: 'Total'
    threshold: 0
    frequency: 'PT15M'
    window: 'PT1H'
  }
  {
    key: 'ingestion-failures'
    display: 'Ingestion failures / poison messages'
    description: 'Recordings failed to ingest ("ingestion errors:") or a change notification exhausted its retries and moved to the poison queue. Retry with POST /api/manage/ingest after fixing the cause.'
    query: 'traces | where message startswith "ingestion errors:" or (message has "MaxDequeueCount" and message has "poison") | summarize failures = count()'
    measure: 'failures'
    aggregation: 'Total'
    threshold: 0
    frequency: 'PT15M'
    window: 'PT1H'
  }
  {
    key: 'subscription-renewal'
    display: 'Graph subscription renewal failed'
    description: 'The subscription_timer failed to create/renew the Graph change-notification subscription. New minicodes are still picked up by the hourly delta timer; fix within 3 days before the subscription expires.'
    query: 'requests | where name == "subscription_timer" and success == false | summarize failures = count()'
    measure: 'failures'
    aggregation: 'Total'
    threshold: 0
    frequency: 'PT1H'
    window: 'PT6H'
  }
]

resource rules 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = [for a in logAlerts: {
  name: 'alert-${namePrefix}-${a.key}'
  location: location
  tags: tags
  properties: {
    displayName: '${namePrefix}: ${a.display}'
    description: a.description
    severity: severity
    enabled: true
    scopes: [
      appInsightsId
    ]
    evaluationFrequency: a.frequency
    windowSize: a.window
    autoMitigate: true
    criteria: {
      allOf: [
        {
          query: a.query
          metricMeasureColumn: a.measure
          timeAggregation: a.aggregation
          operator: 'GreaterThan'
          threshold: a.threshold
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    actions: {
      actionGroups: [
        actionGroup.id
      ]
    }
  }
}]

resource searchThrottling 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: 'alert-${namePrefix}-search-throttling'
  location: 'global'
  tags: tags
  properties: {
    description: 'AI Search throttled more than 5% of search queries (15 min average). Consider a replica or a higher tier - see docs/cost-estimate.md.'
    severity: severity
    enabled: true
    scopes: [
      searchServiceId
    ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    autoMitigate: true
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'throttled'
          metricNamespace: 'Microsoft.Search/searchServices'
          metricName: 'ThrottledSearchQueriesPercentage'
          operator: 'GreaterThan'
          threshold: 5
          timeAggregation: 'Average'
        }
      ]
    }
    actions: [
      {
        actionGroupId: actionGroup.id
      }
    ]
  }
}

var workbookItems = [
  {
    type: 1
    content: {
      json: '## Minicode Learning - operations\nAPI health, search usage, ingestion and Graph notifications. Alerts: resource group > Alerts. Runbook: docs/runbook.md.'
    }
    name: 'intro'
  }
  {
    type: 3
    content: {
      version: 'KqlItem/1.0'
      query: 'requests | where url has "/api/" and url !has "/api/graph/" | summarize requests = count(), failed = countif(toint(resultCode) >= 500), p95ms = percentile(duration, 95) by bin(timestamp, 1h) | order by timestamp asc'
      size: 0
      title: 'Search API: requests, 5xx and p95 latency per hour'
      timeContext: {
        durationMs: 604800000
      }
      queryType: 0
      resourceType: 'microsoft.insights/components'
      visualization: 'linechart'
    }
    name: 'api'
  }
  {
    type: 3
    content: {
      version: 'KqlItem/1.0'
      query: 'requests | where name in (${backgroundFunctions}) | summarize runs = count(), failed = countif(success == false), lastRun = max(timestamp) by name'
      size: 0
      title: 'Background functions (7 days)'
      timeContext: {
        durationMs: 604800000
      }
      queryType: 0
      resourceType: 'microsoft.insights/components'
      visualization: 'table'
    }
    name: 'functions'
  }
  {
    type: 3
    content: {
      version: 'KqlItem/1.0'
      query: 'traces | where message startswith "ingestion " or message startswith "notification sync:" or message startswith "graph subscription:" or message startswith "enrichment:" | project timestamp, severityLevel, message | order by timestamp desc | take 100'
      size: 0
      title: 'Ingestion, notifications and enrichment log (latest 100)'
      timeContext: {
        durationMs: 604800000
      }
      queryType: 0
      resourceType: 'microsoft.insights/components'
      visualization: 'table'
    }
    name: 'ingestion'
  }
  {
    type: 3
    content: {
      version: 'KqlItem/1.0'
      query: 'customEvents | where name in ("search", "search_no_results", "hit_click", "minicode_open", "feedback_click") | summarize events = count() by name, bin(timestamp, 1d) | order by timestamp asc'
      size: 0
      title: 'Learning section usage (only if the portal forwards onTelemetry events to this App Insights)'
      timeContext: {
        durationMs: 2592000000
      }
      queryType: 0
      resourceType: 'microsoft.insights/components'
      visualization: 'barchart'
    }
    name: 'usage'
  }
  {
    type: 3
    content: {
      version: 'KqlItem/1.0'
      query: 'exceptions | summarize count() by problemId, outerMessage | order by count_ desc | take 20'
      size: 0
      title: 'Top exceptions (7 days)'
      timeContext: {
        durationMs: 604800000
      }
      queryType: 0
      resourceType: 'microsoft.insights/components'
      visualization: 'table'
    }
    name: 'exceptions'
  }
]

resource workbook 'Microsoft.Insights/workbooks@2023-06-01' = {
  name: guid(resourceGroup().id, namePrefix, 'minicode-operations')
  location: location
  tags: tags
  kind: 'shared'
  properties: {
    displayName: 'Minicode Learning - operations (${namePrefix})'
    category: 'workbook'
    sourceId: appInsightsId
    serializedData: string({
      version: 'Notebook/1.0'
      items: workbookItems
      isLocked: false
      fallbackResourceIds: [
        appInsightsId
      ]
    })
  }
}

output actionGroupId string = actionGroup.id
output workbookId string = workbook.id
