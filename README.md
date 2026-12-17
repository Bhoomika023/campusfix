# CampusFix
## Secure multi-stage CI/CD pipeline for a campus complaint portal

A local educational prototype for Windows 10/11 with GitHub, Docker, Jenkins and Slack (plus Docker Hub). Python Flask + SQLite + HTML/CSS/JavaScript. No host Python, Maven, Selenium, Kubernetes or paid cloud infrastructure is necessary.

The portal allows a student to submit a complaint, select its category and priority, track and change its status, and view dashboard counts. It stores data in a named Docker volume. The version on the dashboard and /health endpoint identifies the Git commit. This is not an authenticated multi-user campus production system; use dummy data and keep it local.

## 0. Time and prerequisites

Allow about 2–4 hours if installation works normally. First-time WSL installation, large Docker image pulls, Jenkins plugin downloads, or account restrictions may add time. Use a 64-bit Windows PC with hardware virtualization, 8 GB RAM minimum (16 GB preferable), roughly 15–20 GB free space, stable internet and access to install software. Existing tools can be reused.

Accounts: GitHub, Docker Hub, and Slack (a workspace where you can install an incoming webhook). Jenkins runs locally; create a local admin during setup.

Download/install:
- Git for Windows: https://git-scm.com/download/win
- VS Code: https://code.visualstudio.com/download
- Docker Desktop (WSL 2 Linux containers): https://docs.docker.com/desktop/setup/install/windows-install/
- Eclipse Temurin JDK 21 (Windows x64 MSI, select JAVA_HOME and PATH options): https://adoptium.net/temurin/releases/?version=21
- Jenkins LTS WAR (Generic Java package .war): https://www.jenkins.io/download/

Java is only Jenkins's runtime. The actual app is Python.

If WSL is unavailable, run these in an Administrator PowerShell (then restart if requested):
```powershell
wsl --install
wsl --update
wsl --status
```
If virtualization is disabled, enable it in BIOS/UEFI using the PC's vendor guidance. Start Docker Desktop, choose Linux containers / WSL 2 and wait until the engine is running.

Open a NEW PowerShell after installation:
```powershell
git --version
java -version
docker version
docker run --rm hello-world
```
The Docker command should show both client and server; resolve errors before proceeding.

## 1. Unzip and inspect the project

Extract the ZIP. Open the CampusFix folder (the one containing app.py and Jenkinsfile) in VS Code using File > Open Folder. Use Terminal > New Terminal. Choose PowerShell for application/Git commands.

```text
CampusFix/
  app.py                       Flask application and SQLite API
  requirements.txt             Python dependencies
  Dockerfile                   Multi-stage container build, test and runtime
  Jenkinsfile                  Declarative pipeline
  .gitignore                   Excludes local database, secrets, caches
  .dockerignore                Excludes unnecessary build context
  templates/index.html         Dashboard markup
  static/style.css             Responsive UI stylesheet
  static/app.js                Form, API calls, filters and health indicator
  tests/test_app.py            Nine automated unit/integration tests
  scripts/release.ps1          Smoke checks, deployment and rollback
  README.md                    This setup guide
```
If creating manually, create folders templates, static, tests and scripts, then copy each provided file into its exact path. Dockerfile and Jenkinsfile have NO extension. Files beginning with "." are intentional. No database file is needed; SQLite creates it. Do not commit actual credentials.

## 2. Check the application before Jenkins (recommended)

From the CampusFix folder:
```powershell
docker build --target test -t campusfix-test:manual .
docker run --rm campusfix-test:manual
docker build --target runtime --build-arg APP_VERSION=preview -t campusfix:preview .
docker run -d --rm --name campusfix-preview -p 127.0.0.1:8083:8000 campusfix:preview
```

Expected: nine tests report OK. Open http://127.0.0.1:8083/ and submit a sample issue. Open http://127.0.0.1:8083/health and expect {"status":"ok","version":"preview"}. Stop the preview (its temporary data is not the final persistent data):
```powershell
docker stop campusfix-preview
```

## 3. Create accounts and repository

### Docker Hub
1. Sign in or create a free personal Docker account at https://hub.docker.com/; verify your email.
2. Create repository: Repositories > Create repository. Name: campusfix. Visibility: Public (do not publish private source or data). Use your exact Docker Hub namespace.
3. Open Docker account settings > Personal access tokens > Generate new token. Name: campusfix-jenkins; choose short expiry (e.g. 30 days), select repository read/write permissions (no delete or Cloud Sandboxes permissions needed). Copy the token once. It goes only into Jenkins credentials.
4. In VS Code open Jenkinsfile. Change only this line:
```groovy
IMAGE_REPO = 'yourdockerhubusername/campusfix'
```
Replace yourdockerhubusername with your real lowercase Docker Hub username. Save. Never paste the Docker token into the file.

### GitHub
1. Sign in at https://github.com/ (create a free account if needed).
2. Click New repository. Name: campusfix. Use Public for the easiest read-only Jenkins checkout. Do not initialize with README, .gitignore, or license (the project already has files). If your college requires private code, use the private-repo note below.
3. From VS Code PowerShell, configure Git author details (replace placeholder values), initialize and push:
```powershell
git config --global user.name "Your Name"
git config --global user.email "YOUR_GITHUB_EMAIL_OR_NOREPLY_EMAIL"
git init
git add .
git commit -m "Initial CampusFix application and CI/CD pipeline"
git branch -M main
git remote add origin https://github.com/YOUR_GITHUB_USERNAME/campusfix.git
git push -u origin main
git log --oneline
```
Replace the repository URL and author details. Git Credential Manager should open a browser authentication prompt for your first push. Follow the sign-in flow; do not use your account password as a Git HTTPS password. If you prefer a private repository, add a repository-scoped fine-grained GitHub token with Contents read access to Jenkins as a username/password credential and select it in the job's Git configuration; keep it separate from your Docker Hub credentials.

### Slack
1. Open https://slack.com/ and create or sign in to your own free workspace. Create a channel named #campusfix-builds.
2. Navigate to https://api.slack.com/apps and select Create New App > From scratch.
3. App Name: CampusFix CI; choose your workspace.
4. Select Incoming Webhooks and activate it.
5. Click Add New Webhook to Workspace; choose #campusfix-builds and Allow.
6. Copy the generated webhook URL. Treat it as a password; do not share it or add it to GitHub. If a workspace admin blocks app installation, use your own workspace or seek approval.
7. You do not need the Jenkins Slack plugin: this project sends an official Slack incoming-webhook POST in the Jenkins post-build block.

## 4. Start Jenkins locally (do not install as a Windows service for this guide)

Create a folder named C:\Jenkins and put the downloaded Jenkins LTS WAR in it (rename the downloaded file to jenkins.war if necessary). Open an ordinary Command Prompt as your own Windows user, not Administrator. Keep Docker Desktop running.

```bat
cd /d C:\Jenkins
java -jar jenkins.war --httpPort=8080 --httpListenAddress=127.0.0.1
```

If needed, create the folder in File Explorer first. Keep this Command Prompt open. Jenkins uses the same user as Docker Desktop, avoiding a separate Windows service account's permission/PATH issues. Do not expose Jenkins to the internet.

1. Visit http://127.0.0.1:8080/.
2. Copy the file path printed in the Command Prompt for the initial admin password. Open that file and paste its value on Unlock Jenkins.
3. Select Install suggested plugins and wait. Create your admin username/password, save them securely, and keep the Jenkins URL http://127.0.0.1:8080/. Click Start using Jenkins.
4. Manage Jenkins > Plugins > Installed plugins: confirm Pipeline, Git, Credentials Binding and Pipeline: Nodes and Processes (Windows PowerShell step). Install missing ones from Available plugins. Pipeline Stage View is optional but useful for screenshots.
5. Manage Jenkins > System: if Jenkins URL is unset, configure http://127.0.0.1:8080/. A Slack link to this localhost address works only on your own laptop.

## 5. Store both Jenkins credentials

Manage Jenkins > Credentials > System > Global credentials (unrestricted) > Add Credentials. (Labels may differ slightly by version.) Scope: Global.

Credential 1:
- Kind: Username with password
- Username: your Docker Hub username
- Password: your Docker Hub personal access token
- ID: dockerhub-credentials
- Description: CampusFix Docker Hub token

Credential 2:
- Kind: Secret text
- Secret: complete Slack incoming webhook URL
- ID: slack-webhook
- Description: CampusFix Slack webhook

The IDs must match exactly. Never screenshot the secrets, initial admin password, or token.

## 6. Configure the Jenkins job

1. Jenkins dashboard > New Item > enter CampusFix-CI-CD > Pipeline > OK.
2. Scroll to Pipeline. Definition = Pipeline script from SCM.
3. SCM = Git. Repository URL = https://github.com/YOUR_GITHUB_USERNAME/campusfix.git (no placeholder in actual UI).
4. Credentials = None (public repo); for private repo select the GitHub read-only credential.
5. Branch Specifier = */main. Script Path = Jenkinsfile. Keep lightweight checkout if supported. Save.
6. Click Build Now once to install the polling trigger and execute the first pipeline. Do not edit a separate pipeline script in the UI.
7. Click the build number > Console Output to see every stage. A successful run will push an image tagged with COMMIT-BUILDNUMBER and deploy CampusFix on the local laptop. Future Git pushes to main are detected by Jenkins SCM polling, configured in Jenkinsfile to check every minute. No public webhook endpoint is required.

Why polling instead of GitHub webhooks? GitHub cannot reach your private 127.0.0.1 Jenkins; polling provides an actual automatic trigger without a tunnel or paid infrastructure. The assignment's GitHub webhook mechanism is thus replaced with polling; if the instructor explicitly requires a literal webhook, discuss a faculty-approved securely reachable Jenkins host. Slack INCOMING webhook is separate; it posts notifications from Jenkins to Slack, not GitHub.

## 7. Verify the deployment

On a separate PowerShell:
```powershell
docker ps
docker images
docker volume inspect campusfix-data
docker inspect --format '{{.State.Health.Status}}' campusfix
docker inspect --format '{{.Config.User}}' campusfix
Invoke-RestMethod http://127.0.0.1:8081/health
docker logs --tail 20 campusfix
```
Open the actual app at http://127.0.0.1:8081/. Submit a dummy complaint: Broken projector / Classroom / Room 302 / High / The projector does not start. Change status to In progress and Resolved. Try the filters. In Docker Hub, check your campusfix repository's Tags page. In Slack, check #campusfix-builds. Docker's health status may show starting briefly before the first periodic check; Jenkins checks the HTTP endpoint independently.

Ports: localhost 8080 Jenkins, 8081 deployment, 8082 temporary smoke container, 8083 manual preview (if used). Container listens internally at 8000.

## 8. Demo: prove success, automation, failure gate and persistence

### A. Successful update (branch and merge)
From a clean local repo, after the first pipeline succeeds and the app contains at least one complaint:
```powershell
git status
git checkout -b feature/student-helpdesk
```
Open templates/index.html and change `Complaint dashboard` inside the h1 to `CampusFix Student Helpdesk`. Save.
```powershell
git add templates/index.html
git commit -m "Improve campus helpdesk dashboard heading"
git checkout main
git merge --no-ff feature/student-helpdesk -m "Merge student helpdesk UI update"
git push origin main
git log --oneline --graph --all -8
```
Do NOT click Build Now. Wait about 1–2 minutes for polling, plus build time. Watch Jenkins automatically build, test, smoke test, push and deploy. Refresh http://127.0.0.1:8081/ when done: heading and version should change; old complaint should still exist. Verify a new Docker Hub tag and Slack success notification.

### B. Failed update (quality gate)
Do this only after the successful build; keep the previous app and version visible. In app.py change:
```python
if category not in CATEGORIES:
```
to:
```python
if category == "":
```
Keep the indentation unchanged. This intentionally lets an invalid category through. Save, then:
```powershell
git add app.py
git commit -m "Demo: introduce invalid-category regression"
git push origin main
```
Wait for automatic polling. Test test_invalid_category should fail (201 instead of 400). The Jenkins test stage fails; later stages are skipped; no image is pushed and no new deployment replaces the current app. Slack reports FAILURE. Refresh the existing application to show the previous version is still live.

### C. Restore the code
Once the failed pipeline finishes:
```powershell
git revert --no-edit HEAD
git push origin main
```
Wait for the next automatic successful run. Confirm the working validation, green pipeline, new version and Slack message. Do not leave the broken change in main.

### D. Optional Git conflict exercise (separate local branches)
After restoring main, if faculty requests a conflict demonstration, make two branches from main, change the same heading to different text in each and commit. Merge the second into the first to create the conflict, manually edit index.html to remove conflict markers and keep the chosen heading, git add and git commit. Do not push a broken conflict or untested branch to main. This illustrates Experiment 1 without risking the deployed app.

## 9. Pipeline stage explanation and security

- Checkout: retrieves GitHub code and records short commit hash.
- Automated Tests: builds a test-target image and runs nine tests against isolated temporary SQLite databases. A nonzero exit stops the pipeline.
- Build Image: builds a runtime-only image with a versioned tag and non-root user.
- Smoke Test: runs a disposable container on localhost:8082, checks /health and the homepage, then removes it.
- Push to Docker Hub: uses Jenkins credentials and password-stdin; a temporary Docker config keeps the auth separate; image tag combines Git commit and build number.
- Deploy & Verify: stops and renames the previous container, starts the candidate with the named persistent volume, checks HTTP status and expected commit version. If replacement fails, tries to restore previous container. Only one deployment runs at a time.
- Post-build: calls the Slack incoming webhook even on failure. A notification failure is visible in Jenkins and can make an otherwise good build unstable; it is not proof the deployment itself failed.
- Ongoing health: Docker HEALTHCHECK runs every 15 seconds and the UI checks health every 15 seconds while open. Slack is for pipeline notifications, not a 24/7 incident monitoring system.
- Data: parameterized SQL, input validation, limited request size, safe DOM text rendering, security headers and local-only published ports.
- Rollback: container-level only; no database schema migration is implemented. Keep backups before real schema changes. Replacement has a brief downtime; no high availability.
- No credentials in Git, Dockerfile or image. Public GitHub repo write access must remain trusted; Jenkins executes repository-controlled code. This local demo is not production-hardened, has no end-user auth, TLS or authorization, and should not collect real student data. Do not expose Jenkins or app publicly.

## 10. Troubleshooting

| Symptom | Solution |
|---|---|
| 'docker' is not recognized | Reopen terminals after Docker installation; start Docker Desktop; restart Jenkins command prompt so PATH is fresh. |
| Docker server unavailable | Launch Docker Desktop and wait for engine; verify docker version and docker context ls; select a working Linux context. |
| Jenkins java not recognized | Install JDK 21, set PATH/JAVA_HOME, reopen command prompt. |
| Ports already in use | Stop only your conflicting containers; check netstat -ano; or choose new ports consistently in Jenkins launch/script/docs. |
| Jenkins does not trigger after push | Run Build Now once; check branch */main and SCM polling log; make sure git push succeeded and wait at least a minute. |
| Docker Hub access denied | Check IMAGE_REPO, namespace, repo, token read/write scope and credentials ID. Verify account email. |
| Slack failure | Confirm webhook is active, correct secret text credential, workspace authorization and internet. Do not publish webhook URL. |
| Database permission denied | Verify the first dedicated volume is campusfix-data; do not delete a volume containing data. Check ownership inside the container; use a fresh volume only if you have confirmed it's empty or backed up. |
| PowerShell script blocked | Verify Jenkins runs under your account; use a local workspace; consult execution policy settings for CurrentUser. Do not disable security globally. |
| Rollback leftover campusfix-previous | Inspect docker ps -a and logs. If campusfix is confirmed healthy and previous is stopped and no longer needed, remove ONLY campusfix-previous. |
| App unavailable | docker ps -a; docker logs campusfix; inspect Jenkins console for health failures. |
| Tests fail | Read unittest failure log; fix code/test in Git and push. Do not bypass tests. |

## 11. Evidence/screenshots for report

Capture GitHub repository + commit history; Jenkins green pipeline and console test summary; Docker Desktop / docker ps showing healthy campusfix; Docker Hub tags; Slack success and failure messages (no tokens); two app versions with persistent data; red failed test stage and skipped downstream stages; restored green run.

## 12. Suggested viva/demo script

"CampusFix solves a daily campus support problem while demonstrating an end-to-end automated deployment. GitHub stores my code and branch history. Jenkins automatically detects new commits, executes Python tests, builds a non-root Docker image and performs a smoke test. The tested image is uploaded to Docker Hub, then deployed to localhost. A named Docker volume preserves complaint records across deployments. After deployment, Jenkins checks the application's health and version and posts a result to Slack. A deliberately faulty update fails validation and never replaces the working container. This is a secure local educational CI/CD simulation, with credential management, version traceability and rollback attempts."

## 13. Cleanup (after the demonstration)

Keep your data by default. Stop the app with `docker stop campusfix` and restart with `docker start campusfix`. Use Ctrl+C in the Jenkins command prompt to stop Jenkins; restart with the same command and user. Revoke no-longer-needed Docker Hub token and Slack webhook after your assessment. Do not run docker system prune or delete the campusfix-data volume unless you deliberately intend to remove data. The GitHub repo and Docker Hub images remain online until you remove them.

## Official references
- Jenkins WAR: https://www.jenkins.io/doc/book/installing/war-file/
- Jenkins Pipeline syntax: https://www.jenkins.io/doc/book/pipeline/syntax/
- Pipeline using SCM: https://www.jenkins.io/doc/book/pipeline/getting-started/
- Docker Desktop Windows: https://docs.docker.com/desktop/setup/install/windows-install/
- Docker Hub PATs: https://docs.docker.com/security/access-tokens/personal-access-tokens/
- GitHub HTTPS credential manager: https://docs.github.com/en/get-started/git-basics/caching-your-github-credentials-in-git
- Slack incoming webhook: https://api.slack.com/messaging/webhooks

Validation note: Python syntax, JavaScript syntax and static configuration are checked in the preparation environment. Docker, Jenkins, Windows PowerShell, and the Flask dependencies were not available there; execute the supplied tests and full pipeline on your Windows PC before your presentation.
