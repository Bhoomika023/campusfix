pipeline {
    agent any

    options {
        skipDefaultCheckout()
        disableConcurrentBuilds()
        timeout(time: 30, unit: 'MINUTES')
    }

    triggers {
        pollSCM('* * * * *')
    }

    environment {
        // REPLACE the value with your exact lowercase Docker Hub username/repository.
        IMAGE_REPO = 'bhoomika023/campusfix'
    }

    stages {
        stage('Checkout') {
            steps {
                checkout scm
                script {
                    if (env.IMAGE_REPO == 'yourdockerhubusername/campusfix') {
                        error('Set IMAGE_REPO in Jenkinsfile to your Docker Hub repository.')
                    }
                    env.APP_VERSION = bat(script: '@git rev-parse --short=12 HEAD', returnStdout: true).trim()
                    env.IMAGE_TAG = "${env.IMAGE_REPO}:${env.APP_VERSION}-${env.BUILD_NUMBER}"
                }
                echo "Building ${env.IMAGE_TAG}"
                bat 'docker version'
            }
        }

        stage('Automated Tests') {
            steps {
                bat 'docker build --target test -t campusfix-test:%BUILD_NUMBER% .'
                bat 'docker run --rm campusfix-test:%BUILD_NUMBER%'
            }
        }

        stage('Build Image') {
            steps {
                bat 'docker build --target runtime --build-arg APP_VERSION=%APP_VERSION% -t %IMAGE_TAG% .'
            }
        }

        stage('Smoke Test') {
            steps {
                powershell '& ./scripts/release.ps1 -Mode Smoke'
            }
        }

        stage('Push to Docker Hub') {
            steps {
                withCredentials([usernamePassword(credentialsId: 'dockerhub-credentials',
                    usernameVariable: 'DOCKER_USER', passwordVariable: 'DOCKER_TOKEN')]) {
                    powershell '''
                        $ErrorActionPreference = 'Stop'
                        $config = Join-Path $env:TEMP ("campusfix-docker-" + [guid]::NewGuid())
                        New-Item -ItemType Directory -Path $config | Out-Null
                        # Seed an isolated auth file so Docker does not use the user's usual credential store.
                        '{"auths":{"https://index.docker.io/v1/":{}}}' | Set-Content -LiteralPath (Join-Path $config 'config.json') -Encoding Ascii
                        $daemon = docker context inspect --format '{{.Endpoints.docker.Host}}'
                        if ($LASTEXITCODE -ne 0 -or -not $daemon) { throw 'Cannot determine the local Docker endpoint.' }
                        $env:DOCKER_CONFIG = $config
                        Remove-Item Env:DOCKER_CONTEXT -ErrorAction SilentlyContinue
                        $env:DOCKER_HOST = $daemon
                        try {
                            $env:DOCKER_TOKEN | docker login --username $env:DOCKER_USER --password-stdin
                            if ($LASTEXITCODE -ne 0) { throw 'Docker Hub login failed.' }
                            docker push $env:IMAGE_TAG
                            if ($LASTEXITCODE -ne 0) { throw 'Docker Hub push failed.' }
                        } finally {
                            docker logout | Out-Null
                            Remove-Item -LiteralPath $config -Recurse -Force
                        }
                    '''
                }
            }
        }

        stage('Deploy & Verify') {
            steps {
                powershell '& ./scripts/release.ps1 -Mode Deploy'
            }
        }
    }

    post {
        always {
            script {
                // Capture the pipeline result before attempting Slack delivery.
                def result = currentBuild.currentResult
                withEnv(["CAMPUSFIX_RESULT=${result}"]) {
                    catchError(buildResult: 'UNSTABLE', stageResult: 'FAILURE') {
                        withCredentials([string(credentialsId: 'slack-webhook', variable: 'SLACK_WEBHOOK')]) {
                            powershell '''
                                $ErrorActionPreference = 'Stop'
                                $version = $env:APP_VERSION
                                if (-not $version) { $version = 'unknown' }
                                $body = @{
                                    text = "CampusFix | $env:CAMPUSFIX_RESULT | Build #$env:BUILD_NUMBER | Version: $version | $env:BUILD_URL"
                                } | ConvertTo-Json -Compress
                                try {
                                    Invoke-RestMethod -Uri $env:SLACK_WEBHOOK -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 15 | Out-Null
                                    Write-Host 'Slack notification sent.'
                                } catch {
                                    throw 'Slack notification failed. Check the credential and network connection.'
                                }
                            '''
                        }
                    }
                }
                // Test images are disposable. The tagged runtime image is retained for traceability.
                bat returnStatus: true, script: '@docker image rm campusfix-test:%BUILD_NUMBER%'
            }
        }
    }
}
