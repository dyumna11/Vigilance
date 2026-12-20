# Vigilance
### AI-Powered Winter Emergency Coordination System

Vigilance is an AI-powered emergency coordination platform designed to support district control rooms during severe winter conditions in mountainous regions. It helps authorities process distress reports, identify critical situations, prioritize incidents, and coordinate limited emergency resources such as rescue teams, helicopters, ambulances, and shelters.

The system simulates how an emergency response team can make faster and more informed decisions when multiple incidents occur simultaneously and resources are limited.

## Problem Statement

During severe winter conditions, mountainous regions face challenges such as heavy snowfall, blocked roads, power outages, stranded travellers, hypothermia risks, and overcrowded shelters. Emergency control rooms often receive distress messages in different languages and formats, making it difficult to quickly understand, prioritize, and respond to every situation.

The problem becomes more challenging when multiple critical incidents compete for the same limited resources. Dispatching resources without considering urgency, availability, weather conditions, and travel time can lead to inefficient allocation.

Vigilance addresses this challenge by combining AI-assisted incident understanding, resource allocation, policy enforcement, and human approval into a unified coordination system.

## Our Solution

Vigilance converts unstructured distress messages into structured emergency incidents. It evaluates the severity and urgency of each incident, considers available resources and environmental constraints, and recommends suitable response actions.

The platform also accounts for resource scarcity and dependencies between incidents. For example, blocked roads can leave people stranded, increasing their exposure to extreme cold and creating additional demand for shelters.

Rather than allowing an AI agent to make unrestricted dispatch decisions, Vigilance uses policy-based authorization and human approval for sensitive actions. This creates a more controlled and explainable emergency coordination workflow.

## Key Features

**Incident Understanding:** Processes distress messages in Hindi, English, and Hinglish and converts them into structured incident information.

**Incident Prioritization:** Evaluates incidents based on severity, urgency, available information, and environmental conditions.

**Resource Allocation:** Considers the availability and suitability of rescue resources when recommending assignments.

**Scarcity Management:** Handles situations where multiple critical incidents compete for limited resources.

**Weather and Road Awareness:** Considers blocked routes, snowfall, and changing environmental conditions when evaluating response options.

**Policy-Based Authorization:** Uses Cedar policies to evaluate whether proposed actions are permitted.

**Human-in-the-Loop Approval:** Requires supervisor approval for sensitive decisions, such as high-risk helicopter dispatches.

**Audit Logging:** Records important decisions, approvals, and system actions to support transparency and traceability.

## Architecture

Vigilance uses a serverless architecture designed around AWS services.

The backend exposes REST API endpoints through Amazon API Gateway. AWS Lambda functions handle incoming requests and coordinate incident processing, resource allocation, approval workflows, and policy checks. Amazon DynamoDB is used to store incidents, resources, assignments, road conditions, shelters, protocols, and audit records.

Cedar provides policy-based authorization to evaluate proposed actions before they are allowed. Human approval is incorporated into sensitive decisions, such as high-risk helicopter dispatches.

The current demonstration uses mock and replay-based processing to simulate incident understanding and decision-making without relying on a live external AI model.

The infrastructure is defined using AWS Serverless Application Model (AWS SAM) and AWS CloudFormation.

## Technology Stack

**Backend:** Python 3.12, AWS Lambda, REST APIs

**Cloud Infrastructure:** AWS SAM, Amazon API Gateway, AWS CloudFormation

**Database:** Amazon DynamoDB

**Authorization:** Cedar Policy Language

**Frontend:** React, Vite, JavaScript

**Processing:** Mock and replay-based incident processing and resource coordination

## API Endpoints

The backend provides the following endpoints:

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/surge` | Process incoming distress reports and coordinate incident handling |
| GET | `/incidents` | Retrieve registered incidents |
| GET | `/resources` | Retrieve available emergency resources |
| GET | `/audit` | Retrieve system audit records |
| POST | `/approve` | Process supervisor approval requests |
| POST | `/guard` | Evaluate proposed actions against authorization policies |

## Example Scenario

Consider a severe winter storm where two groups of stranded people require helicopter rescue. Only one helicopter is available, and the weather window is limited to 35 minutes. The estimated rescue missions require 20 and 22 minutes respectively.

Both incidents may be critical, but the system cannot simply assign the same helicopter to both missions. Vigilance evaluates urgency, resource availability, and operational constraints before recommending an allocation.

A sensitive dispatch decision can be sent for supervisor approval, while conflicting or infeasible assignments are flagged for human review. The system records the reasoning and outcome to maintain an auditable decision trail.

This scenario demonstrates how Vigilance handles competing emergencies instead of treating every incident independently.

## Project Structure

The project is organized into separate components for backend processing, frontend development, infrastructure configuration, and supporting application logic.

```text
Winter_Hacks/
│
├── backend/
│   └── handlers/
│       ├── surge_handler.py
│       ├── incidents_handler.py
│       ├── resources_handler.py
│       ├── audit_handler.py
│       ├── approval_handler.py
│       └── guard_handler.py
│
├── web/
│   └── React frontend
│
├── infra/
│   └── template.yaml
│
├── vigilance-aws/
│   └── Supporting application logic
│
├── tests/
├── requirements.txt
├── samconfig.toml
└── README.md
```

The exact directory structure may evolve as the Lambda packaging configuration is optimized.

## Running the Project Locally

Clone the repository and navigate to the project directory.

```bash
git clone <repository-url>
cd Winter_Hacks
```

Create and activate a Python virtual environment, then install the required dependencies.

```bash
python -m venv .venv
```

On Windows:

```bash
.venv\Scripts\activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

For the frontend, navigate to the web directory and install the Node.js dependencies.

```bash
cd web
npm install
npm run dev
```

Local backend execution depends on the configured environment variables and the selected mock or replay mode.

## AWS Deployment

The infrastructure is defined in `infra/template.yaml`. AWS SAM is used to build and deploy the serverless application.

Validate the template:

```bash
sam validate --template-file infra/template.yaml --lint
```

Build the application:

```bash
sam build --template-file infra/template.yaml --use-container
```

Deploy using the configured AWS profile and region:

```bash
sam deploy --guided --profile vigilance --region ap-southeast-2
```

Before deployment, ensure that each Lambda function packages only its required backend source code and runtime dependencies. Frontend dependencies, local virtual environments, tests, and development files should not be included in Lambda deployment artifacts.

## Future Scope

Future improvements include more advanced resource optimization, improved multilingual incident understanding, real-time weather integration, enhanced dependency modelling, richer decision explanations, and expanded policy enforcement.

The long-term objective is to develop a reliable decision-support platform that helps emergency coordinators understand evolving situations, manage scarce resources, and make more informed decisions during extreme winter conditions.
