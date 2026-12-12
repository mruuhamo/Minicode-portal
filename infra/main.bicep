// Minicode Learning section - environment entry point (subscription scope).
// Deploy: az deployment sub create -l <region> -f infra/main.bicep -p infra/env/<env>.bicepparam
targetScope = 'subscription'

@allowed([
  'dev'
  'prod'
])
param environmentName string

param location string = 'swedencentral'

@description('Short workload name used in resource names.')
param workload string = 'minicode'

param tags object = {}

@description('Search SKU: basic for dev, standard if prod needs more storage/replicas.')
param searchSku string = 'basic'

@description('Semantic ranker plan (free = 1000 queries/month). Ignored for the free search SKU.')
@allowed([
  'disabled'
  'free'
  'standard'
])
param semanticSearch string = 'free'

@description('Prefix of the AI Search indexes (<prefix>-recordings, <prefix>-chunks).')
param searchIndexPrefix string = 'minicode'

@description('Enrichment LLM: azure-openai[:deployment] or claude-foundry[:deployment] - pick from docs/model-comparison.md.')
param llmProvider string = 'azure-openai'

@description('Azure OpenAI chat deployment used for enrichment (must exist in aiDeployments).')
param chatDeployment string = 'gpt-4.1-mini'

@description('Embedding deployment and dimensions; dimensions are baked into the chunk index vector field.')
param embeddingDeployment string = 'text-embedding-3-large'

param embeddingDimensions int = 1024

@description('Foundry resource endpoint hosting the Claude deployment (https://<res>.services.ai.azure.com). Empty = AI Services endpoint.')
param claudeFoundryEndpoint string = ''

param claudeDeployment string = 'claude-sonnet-4-6'

@description('Show the expiring-soon badge when a recording expires within this many days (Teams auto-expiry).')
@minValue(1)
param expiryWarningDays int = 30

@description('SharePoint folder (on the minicode site) that admin uploads are stored in. Needs a Sites.Selected write grant.')
param uploadFolder string = 'Minicode uploads'

@description('Largest video an admin can upload, in MB.')
@minValue(1)
param uploadMaxMb int = 2048

@description('Language of the generated summaries.')
param summaryLanguage string = 'English'

@description('Azure OpenAI model deployments (see modules/ai.bicep).')
param aiDeployments array?

@description('Backend API app registration client ID (Entra ID). Leave empty until the app reg exists.')
param apiClientId string = ''

@description('Browser origins allowed to call the Search API (portal / Learning section host), e.g. https://portal.contoso.com.')
param corsAllowedOrigins array = []

@description('SharePoint site ID of the minicode Teams channel (Graph). Leave empty until Sites.Selected is granted.')
param minicodeSiteId string = ''

@description('Folder of the channel recordings inside the site\'s default document library ("<Channel>/Recordings").')
param minicodeFolderPath string = 'General/Recordings'

@description('Graph change notifications for new recordings (week 5). Needs Key Vault secrets graph-notification-url (webhook URL incl. ?code=<function key>) and graph-client-state (random >= 16 chars) before enabling.')
param notificationsEnabled bool = false

@description('NCRONTAB schedule of the Graph subscription create/renew timer.')
param subscriptionSchedule string = '0 15 */12 * * *'

@description('NCRONTAB schedule of the incremental ingestion timer (Graph delta + polling Speech jobs).')
param ingestionSchedule string = '0 0 * * * *'

@description('Primary Speech locale; language identification picks between the candidates.')
param speechLocale string = 'fi-FI'

@description('Monthly budget for the resource group. 0 = no budget.')
param monthlyBudget int = 0

@description('Extra budget e-mail recipients (resource group Owners and the alert action group are always notified).')
param budgetContactEmails array = []

param budgetStartDate string = utcNow('yyyy-MM-01')

@description('Deploy the week 6 alerts, action group and operations workbook.')
param alertsEnabled bool = true

@description('E-mail recipients of operational alerts and budget alerts (ops / portal team).')
param alertEmails array = []

var namePrefix = '${workload}-${environmentName}'
// Globally unique names need a suffix; keep it stable per subscription + env.
var suffix = take(uniqueString(subscription().id, workload, environmentName), 6)
var allTags = union(tags, {
  workload: workload
  environment: environmentName
})

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: 'rg-${namePrefix}'
  location: location
  tags: allTags
}

module monitoring 'modules/monitoring.bicep' = {
  scope: rg
  name: 'monitoring'
  params: {
    location: location
    namePrefix: namePrefix
    tags: allTags
    retentionInDays: environmentName == 'prod' ? 90 : 30
  }
}

module keyVault 'modules/keyvault.bicep' = {
  scope: rg
  name: 'keyvault'
  params: {
    location: location
    name: 'kv-${workload}-${environmentName}-${suffix}'
    tags: allTags
    logAnalyticsId: monitoring.outputs.logAnalyticsId
    enablePurgeProtection: environmentName == 'prod'
  }
}

module storage 'modules/storage.bicep' = {
  scope: rg
  name: 'storage'
  params: {
    location: location
    name: take('st${workload}${environmentName}${suffix}', 24)
    tags: allTags
    skuName: environmentName == 'prod' ? 'Standard_ZRS' : 'Standard_LRS'
  }
}

module cosmos 'modules/cosmos.bicep' = {
  scope: rg
  name: 'cosmos'
  params: {
    location: location
    name: 'cosmos-${namePrefix}-${suffix}'
    tags: allTags
  }
}

module search 'modules/search.bicep' = {
  scope: rg
  name: 'search'
  params: {
    location: location
    name: 'srch-${namePrefix}-${suffix}'
    tags: allTags
    sku: searchSku
    semanticSearch: semanticSearch
  }
}

module ai 'modules/ai.bicep' = {
  scope: rg
  name: 'ai'
  params: {
    location: location
    name: 'ais-${namePrefix}-${suffix}'
    tags: allTags
    deployments: aiDeployments
  }
}

module functionApp 'modules/functionapp.bicep' = {
  scope: rg
  name: 'functionapp'
  params: {
    location: location
    namePrefix: '${namePrefix}-${suffix}'
    tags: allTags
    storageAccountName: storage.outputs.name
    deploymentContainerUrl: storage.outputs.deploymentContainerUrl
    appInsightsConnectionString: monitoring.outputs.appInsightsConnectionString
    apiClientId: apiClientId
    corsAllowedOrigins: corsAllowedOrigins
    appSettings: {
      MINICODE_ENVIRONMENT: environmentName
      MINICODE_SOURCE: empty(minicodeSiteId) ? 'mock' : 'graph'
      MINICODE_SITE_ID: minicodeSiteId
      MINICODE_FOLDER_PATH: minicodeFolderPath
      MINICODE_STORAGE: 'azure'
      MINICODE_SPEECH: 'auto'
      SPEECH_LOCALE: speechLocale
      SPEECH_CANDIDATE_LOCALES: 'fi-FI,en-US'
      BACKFILL_SCHEDULE: ingestionSchedule
      BACKFILL_LOOKBACK_DAYS: '365'
      INGESTION_ENABLED: 'true'
      NOTIFICATIONS_ENABLED: string(notificationsEnabled)
      NOTIFICATION_QUEUE: storage.outputs.notificationQueueName
      SUBSCRIPTION_SCHEDULE: subscriptionSchedule
      // Secrets stay in Key Vault (the webhook URL embeds the function key); resolved via the app's managed identity.
      GRAPH_NOTIFICATION_URL: '@Microsoft.KeyVault(VaultName=${keyVault.outputs.name};SecretName=graph-notification-url)'
      GRAPH_CLIENT_STATE: '@Microsoft.KeyVault(VaultName=${keyVault.outputs.name};SecretName=graph-client-state)'
      KEY_VAULT_URI: keyVault.outputs.uri
      STORAGE_BLOB_ENDPOINT: storage.outputs.blobEndpoint
      COSMOS_ENDPOINT: cosmos.outputs.endpoint
      COSMOS_DATABASE: cosmos.outputs.databaseName
      COSMOS_CONTAINER: cosmos.outputs.containerName
      COSMOS_AUDIT_CONTAINER: cosmos.outputs.auditContainerName
      MINICODE_REPOSITORY: 'cosmos'
      SEARCH_ENDPOINT: search.outputs.endpoint
      SEARCH_BACKEND: 'azure'
      SEARCH_INDEX_PREFIX: searchIndexPrefix
      SEMANTIC_RANKER: string(semanticSearch != 'disabled' && searchSku != 'free')
      AI_SERVICES_ENDPOINT: ai.outputs.endpoint
      ENRICHMENT_ENABLED: 'true'
      LLM_PROVIDER: llmProvider
      AZURE_OPENAI_CHAT_DEPLOYMENT: chatDeployment
      AZURE_OPENAI_EMBEDDING_DEPLOYMENT: embeddingDeployment
      EMBEDDINGS_PROVIDER: 'azure-openai'
      EMBEDDING_DIMENSIONS: string(embeddingDimensions)
      CLAUDE_FOUNDRY_ENDPOINT: empty(claudeFoundryEndpoint) ? ai.outputs.endpoint : claudeFoundryEndpoint
      CLAUDE_DEPLOYMENT: claudeDeployment
      SUMMARY_LANGUAGE: summaryLanguage
      EXPIRY_WARNING_DAYS: string(expiryWarningDays)
      UPLOAD_FOLDER: uploadFolder
      UPLOAD_MAX_MB: string(uploadMaxMb)
      AUTH_MODE: 'entra' // never 'dev' in Azure; the code also refuses dev mode in prod
      AUTH_TENANT_ID: subscription().tenantId
      API_CLIENT_ID: apiClientId
    }
  }
}

module rbac 'modules/rbac.bicep' = {
  scope: rg
  name: 'rbac'
  params: {
    functionPrincipalId: functionApp.outputs.principalId
    searchPrincipalId: search.outputs.principalId
    storageAccountName: storage.outputs.name
    keyVaultName: keyVault.outputs.name
    cosmosAccountName: cosmos.outputs.name
    searchServiceName: search.outputs.name
    aiServicesName: ai.outputs.name
  }
}

module alerts 'modules/alerts.bicep' = if (alertsEnabled) {
  scope: rg
  name: 'alerts'
  params: {
    location: location
    namePrefix: namePrefix
    tags: allTags
    appInsightsId: monitoring.outputs.appInsightsId
    searchServiceId: search.outputs.id
    alertEmails: alertEmails
    severity: environmentName == 'prod' ? 1 : 3
  }
}

module budget 'modules/budget.bicep' = if (monthlyBudget > 0) {
  scope: rg
  name: 'budget'
  params: {
    name: 'budget-${namePrefix}'
    amount: monthlyBudget
    startDate: budgetStartDate
    contactEmails: union(budgetContactEmails, alertEmails)
    actionGroupId: alertsEnabled ? alerts!.outputs.actionGroupId : ''
  }
}

output resourceGroupName string = rg.name
output functionAppName string = functionApp.outputs.name
output functionAppHostName string = functionApp.outputs.defaultHostName
output keyVaultName string = keyVault.outputs.name
output storageAccountName string = storage.outputs.name
output cosmosEndpoint string = cosmos.outputs.endpoint
output searchEndpoint string = search.outputs.endpoint
output aiServicesEndpoint string = ai.outputs.endpoint
output searchIndexes array = [
  '${searchIndexPrefix}-recordings'
  '${searchIndexPrefix}-chunks'
]
