// Logic Apps, their diagnostics, the Event Grid subscription and the failure alert.
// Deployed after the function code is published, because the HTTP actions need a function key.

targetScope = 'resourceGroup'

param location string = 'swedencentral'
param prefix string = 'se4458a3'

param functionAppName string
param storageAccountName string
param systemTopicName string
param logAnalyticsWorkspaceId string

@secure()
@description('Function key, read with az functionapp keys list and never stored in the repository')
param functionKey string

@description('Address that receives the failed-run alert. Empty to skip the alert.')
param alertEmail string = ''

var functionBaseUrl = 'https://${functionAppName}.azurewebsites.net'

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' existing = {
  name: storageAccountName
}

resource systemTopic 'Microsoft.EventGrid/systemTopics@2022-06-15' existing = {
  name: systemTopicName
}

resource registrationFlow 'Microsoft.Logic/workflows@2019-05-01' = {
  name: 'la-registration'
  location: location
  properties: {
    state: 'Enabled'
    definition: loadJsonContent('../workflows/la-registration.json')
    parameters: {
      functionBaseUrl: { value: functionBaseUrl }
      functionKey: { value: functionKey }
    }
  }
}

// The report starts disabled so the five-minute schedule costs nothing until it is switched on.
resource reportFlow 'Microsoft.Logic/workflows@2019-05-01' = {
  name: 'la-report'
  location: location
  properties: {
    state: 'Disabled'
    definition: loadJsonContent('../workflows/la-report.json')
    parameters: {
      functionBaseUrl: { value: functionBaseUrl }
      functionKey: { value: functionKey }
    }
  }
}

resource registrationDiagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  scope: registrationFlow
  name: 'to-log-analytics'
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logs: [ { category: 'WorkflowRuntime', enabled: true } ]
    metrics: [ { category: 'AllMetrics', enabled: true } ]
  }
}

resource reportDiagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  scope: reportFlow
  name: 'to-log-analytics'
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logs: [ { category: 'WorkflowRuntime', enabled: true } ]
    metrics: [ { category: 'AllMetrics', enabled: true } ]
  }
}

// Only new .json blobs written to the incoming container start a run. Reports and notifications
// are written to other containers, so the workflow's own output cannot trigger it again.
resource uploadSubscription 'Microsoft.EventGrid/systemTopics/eventSubscriptions@2022-06-15' = {
  parent: systemTopic
  name: 'evs-registration-upload'
  properties: {
    destination: {
      endpointType: 'WebHook'
      properties: {
        endpointUrl: listCallbackUrl('${registrationFlow.id}/triggers/manual', '2019-05-01').value
        maxEventsPerBatch: 1
        preferredBatchSizeInKilobytes: 64
      }
    }
    filter: {
      includedEventTypes: [ 'Microsoft.Storage.BlobCreated' ]
      subjectBeginsWith: '/blobServices/default/containers/incoming/blobs/'
      subjectEndsWith: '.json'
      advancedFilters: [
        {
          operatorType: 'StringIn'
          key: 'data.api'
          values: [ 'PutBlob', 'PutBlockList', 'FlushWithClose' ]
        }
      ]
    }
    retryPolicy: {
      maxDeliveryAttempts: 5
      eventTimeToLiveInMinutes: 60
    }
    deadLetterDestination: {
      endpointType: 'StorageBlob'
      properties: {
        resourceId: storage.id
        blobContainerName: 'deadletter'
      }
    }
  }
}

resource alertGroup 'Microsoft.Insights/actionGroups@2023-01-01' = if (!empty(alertEmail)) {
  name: 'ag-${prefix}'
  location: 'global'
  properties: {
    groupShortName: 'a3alerts'
    enabled: true
    emailReceivers: [ { name: 'owner', emailAddress: alertEmail, useCommonAlertSchema: true } ]
  }
}

resource failedRunAlert 'Microsoft.Insights/metricAlerts@2018-03-01' = if (!empty(alertEmail)) {
  name: 'alert-registration-failed-runs'
  location: 'global'
  properties: {
    description: 'A registration workflow run ended in the Failed state'
    severity: 2
    enabled: true
    scopes: [ registrationFlow.id ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT5M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          name: 'failedRuns'
          criterionType: 'StaticThresholdCriterion'
          metricName: 'RunsFailed'
          metricNamespace: 'Microsoft.Logic/workflows'
          operator: 'GreaterThan'
          threshold: 0
          timeAggregation: 'Total'
        }
      ]
    }
    actions: [ { actionGroupId: alertGroup.id } ]
  }
}

output registrationWorkflow string = registrationFlow.name
output reportWorkflow string = reportFlow.name
