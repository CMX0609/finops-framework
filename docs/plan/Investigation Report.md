<!-- Investigation Report (TP071180), converted from the submitted .docx on 2026-11-28 for reference.
Tables 1-5 and 7 were embedded as images in the Word file and are rebuilt here from their text; figures (charts, diagrams, forms) are omitted and only their captions remain. Content is otherwise unchanged. -->

# Design and Implementation of an Event-Driven Serverless FinOps Framework for AWS Cloud Cost Governance

> 
>
> **By**
>
> **CHAI MING XUAN**
>
> **TP071180**
>
> **APUU3F2605IT(CE)**
>
> A report submitted in partial fulfillment of the requirements for the degree of
>
> B.Sc. (Hons) Information Technology Specialism in Cloud Engineering
>
> at Asia Pacific University of Technology and Innovation
>
> **Supervised by Nur Azyyati Binti Ahmad**
>
> **2<sup>nd</sup> Marker: Nurul Ainaa Muhamad Shaari**
>
> **2026**

# Acknowledgement

I would like to record my sincere thanks to my supervisor, Ms Nur Azyyati binti Ahmad, whose guidance shaped this project well beyond the point where I would have taken it alone. When the architecture was first presented to her, she did not simply approve of it. She asked how the system would tell one category of anomaly apart from another, and that single question exposed a gap I had not seen at all. Her suggestion to bring machine learning and Infrastructure as Code into the design, paired with her insistence that I run a technical feasibility study rather than just adopt her feedback uncritically, is what brought AWS Cost Anomaly Detection and CloudFormation into the framework. That exchange is where I learned more about engineering judgement than any chapter of reading gave me.

My thanks are also due to Ms Raja Norliana Raja Mohamad, the Final Year Project manager, whose briefings and documentation gave the whole cohort a clear structure to work against. Knowing what a chapter is meant to contain before writing it saves a great deal of wasted effort, and much of the shape of this report is owed to those materials.

I am grateful as well to Ms Nurul Ainaa Muhamad Shaari, my second marker, for the time given to reviewing and assessing this work, and to the School of Technology for the resources made available throughout the semester.

Finally, my thanks go to the 33 practitioners who answered the survey. None of them had anything at all to gain from a student questionnaire, and several told me plainly that they would not trust an automated system to delete anything. That answer was not what I had hoped to hear, and it is the most valuable finding in the whole report, because it is the reason this framework now ships with dry-run mode as its default rather than as an afterthought.

# Abstract

Cloud platforms let any engineer provision infrastructure in seconds, and industry surveys report that between twenty-seven and thirty-two percent of that spending is wasted on idle or abandoned resources. An event-driven serverless FinOps framework on Amazon Web Services is designed here to detect waste conditions, categorize spending anomalies through machine learning, and remediate them automatically inside configurable safety boundaries. Four methods informed that design. A literature review, document analysis of AWS billing mechanics, a comparative evaluation of three existing tools, and a survey of thirty-three practitioners across the four target user groups are what the framework is built on. Only two of eleven catalogued waste conditions support a reversible stop operation, while every remaining one requires permanent deletion or release. Twenty-four respondents consider manual cost review inadequate and just seven will accept automated deletion, and that tension is what justifies a tiered safety model built on dry-run defaults and approval gating. Fourteen traceable requirements followed from the survey analysis. Smaller organizations gain cost governance without dedicated FinOps staffing, and the framework supports Sustainable Development Goal 9 on industry, innovation and infrastructure, alongside Goals 12 and 13 through reduced consumption of unused data center capacity.

*Keywords* — FinOps, Cloud Cost Governance, Serverless Computing, Infrastructure as Code, Anomaly Detection, Amazon Web Services

# Chapter 1: Introduction

## 1.1 Introduction

The advancement of cloud computing has reformed how organizations design, implement and deploy their information technology infrastructure. Over the past few decades, organizations in the world of all scales have consistently transitioned their capital-intensive on-premises hardware deployment into elastic, consumption-based cloud services. Out of all the cloud service providers, Amazon Web Services (AWS) stand out, and was recognized as leading, most comprehensive and widely adopted globally, it is the central for the cloud transition, offering over 200 or more featured services that span across compute, storage, networking, databases, analytics and artificial intelligence (Amazon, 2026). Cloud platforms have provided flexibility and scalability, enabling businesses to innovate, reduce time-to-market and eliminate the burden of physical traditional infrastructure management.

However, the flexibility nature of cloud computing also comes with governance challenges at the same time, one of the most notably being “cloud financial waste” (Paul, 2023), this specific issue was proven by the industry to be slow to resolve. One of the main things that differentiate traditional on-premises environments, and a cloud infrastructure is the costing structure, the traditional has a mostly fixed and visible upfront cost, while cloud being dynamic and highly dependent on the configuration decisions made in each layer of the stacks. In scenario where a resource was provisioned for a project but was then abandoned, compute instances still run actively despite having low workload activity, storage was detached from an active system, and database instances allocated for more than their requirements, all of these will still generate financial cost without actually bringing any business value, meaning the bill came from these scenario is a total waste to the owner. Moreover, industry analysts have consistently estimate that 30-35% of an organization’s annual total cloud expenditure was contributed by this kind of waste (Luxner, 2023).

In response to this challenge, FinOps was proposed, a structured framework that bring financial accountability to cloud operations. The FinOps Foundation defines FinOps as a cloud financial management discipline and practice for organizations to maximize their business value, by using data-driven spending decisions in their engineering, financing and teams’ collaboration (FinOpFoundation, 2026). However, despite the growing adoption of FinOps, majority of organizations still relies on manual processes, particularly small to medium sized enterprise (SMEs) due to operational reality, their engineers will periodically review the cost dashboards, generate ad-hoc reports, and remove unused resources manually, which is very inconsistent and unscalable. The manual approach is essentially a direct conflict with the scalable and dynamic nature of modern multi-account cloud environments, where hundreds of resourced is created, modified and removed across multiple AWS accounts in a single day.

In this Investigation Report, it will present the design and implementation of an Event-Driven Serverless FinOps Framework for AWS Cloud Cost Governance, a cloud-native and event-driven system built entirely upon AWS services. The proposed framework is not conceived as a commercial product, service or end-user application, but as a deployable template of architecture and configuration framework for references. The framework is designed and built with the combinations of set of infrastructure definitions, scripts (specifically Python), and strict operation policies that can be then manifested within an AWS environment to monitor resource utilization, cost anomalies detection and waste condition, then execute the pre-configured automatic remediation actions under safety boundaries and provide visualized summaries through a real time dashboard. By applying the core concepts and practices of FinOps into this replicable and version-controlled infrastructure, the framework aimed to address the scalability and consistency issues of manual cloud cost governing and demonstrate the capabilities of AWS native automation in cost reduction without requiring FinOps personnel.

## 1.2 Problem Background

### 1.2.1 The Cloud Waste Problem

In comparison to other technological shifts, the use of the public cloud infrastructure has grown at a faster annual rate than most others. According to Gartner (Gartner, 2023), the end-user spending on public cloud infrastructure services stood at roughly 597 billion USD in 2023, and this is expected to keep growing into 2027. AWS acting as the leader among all cloud infrastructure providers, taking up average of 30% of the market share throughout 2020 to 2025 (RENO, 2025). As organizations increasingly expand their cloud infrastructure, the difficulty of cost management, too, increases significantly, a single AWS account could contain dozens of active services with individual line-item charges based on compute hours, amount of data transferred, API calls, storage usage, and reserved capacity.

The primary problem being the visibility and governance on scale. For a few examples, a developer who creates an EC2 instance to test a workload may not provide any procedure of decommissioning it after the project ends, the instance will continue to charge hourly until it was discovered and disabled. Moreover, if an Elastic Block Store (EBS) is detached from an instance during migration and is not deleted, it will continue to generate storage charges. Furthermore, a reserved but not attached Elastic IP address will cause AWS to charge for unused reservation. In addition, provisioning an RDS database instance for peak load testing but underutilized during production’s quite period, will still lead to computing and license charges. Though such cases of wastefulness might seem unimportant individually, when taken together, they produce 30-35% of waste figures that are consistently reported by various surveys across the industry (Luxner, 2023).

All these challenges grow further in multi-account environments, which is the recommended architecture approach for enterprise AWS deployment. AWS suggests using multiple accounts to achieve workload isolation, implementation of security boundaries, and cost allocation (Amazon, 2025). As such, the scope of the waste problem becomes even wider, waste cases could occur in any phases such as development, staging, testing, and production accounts simultaneously without a unified method to detect and remediate.

### 1.2.2 Limitations of Manual Approach

The standard practice of cloud cost governance for organizations without FinOps capacities is regular manual review. The engineers will access the AWS Cost Management Console, review the data in Cost Explorer dashboard, look through the recommendations from Trusted Advisor then manually resolve the discovered issues. This approach has three limitations, making it insufficient as a governance mechanism.

First being its reactive nature. The process of manual review is normally scheduled accordingly with the billing cycle, which means that a waste condition would have time to develop and accumulate expenses for several weeks before it was discovered and resolved. FinOps Foundation stated that the average time between a cloud waste situation appeared and discovered by manual reviews is 14 to 30 days for organization without automation, which is a significant period of unnecessary cost (FinOpsFoundation, 2026).

Secondly, it is the inconsistency and reliance on individual diligence. The efficiency of manual cost reviews entirely depends on the availability, attention and cloud financial literacy of the engineers that are responsible for conducting them. In an environment where the workload is high, infrastructure changes take place frequently and engineers are primary focusing on delivery targets, meaning cost management activities are frequently postponed. This problem of balancing between workload and operational governance was described by Leitner and Cito as one of the defining features of cloud-native development culture, stating that cost awareness rarely becomes a part in the development process itself. (Philipp Leitner, Juergen Cito, 2016).

Thirdly, manual reviews lack scalability in relation to environment complexity. With the increase in the number of AWS services, accounts and regions used by an organization, the amount of efforts needed for cost review process will also increase. What is manageable for a team that only uses only several EC2 instances becomes infeasible for an organization that runs hundreds of different workloads across multiple accounts and regions. According to Potdar et al., argument was made that automation of cloud resources lifecycle management is not just for convenience but is a necessity for organizations operating at cloud scale (Potdar et al., 2020).

### 1.2.3 The Gap of Existing Tools

While FinOps platforms for commercial use, such as CloudHealth by VMware, Apptio Cloudability, and Spot.io exist to address cloud cost management, but with their target user as large enterprise, it creates a barrier that limits their use by SMEs, academic researchers, and organization that need tight integration with AWS. These tools are typically SaaS-based products that require data export from AWS environment, raising questions about the data residency, extra subscription costs, and leads to vendor dependency (Gill et al., 2022). Moreover, they offer limited programmability to customize the remediation logic and was not transparency with their automation architecture for academic studies or adoption by institutions.

AWS itself provides native cost management services, such as Cost Explorer, AWS Budgets, AWS Cost Anomaly Detection (CAD), Trusted Advisor and AWS Compute Optimizer, but these services are independent and act as stand-alone products, lacking a unified automation layer connecting the detection, remediation and reporting process. The absence of a serverless automation framework that would be able to integrate these native services into one event-driven FinOps pipeline is the technical gap this project targeted to address.

### 1.2.4 Relevance to Sustainable Development Goals

Beyond the significance of cloud waste in technical implications, it also has environmental importance. Data centers that host cloud infrastructure consume a significant amount of electrical energy globally. The International Energy Agency states that data centers consume 1 to 1.5% of the total electricity used globally, and there is an increasing portion of cloud infrastructure involved in the total amount of electricity consumed (IEA, 2026). Cloud waste that happens due to inefficiency in cloud resource consumption is basically same as leaving lights turned on in an unused building, unnecessary to the energy demand. Thus, by reducing cloud waste with automated resource lifecycle management, this framework has achieved United Nations’ Sustainable Development Goals (SDGs) 8 (Decent Work and Economic Growth), 12 (Responsible Consumption and Production) and 13 (Climate Action) along with the primary SDG 9 (Industry, Innovation and Infrastructure) through decreasing the operational costs of cloud technology for small and medium-sized enterprises.

## 1.3 Project Aim

The aim of this project is to design, implement, and evaluate an automated serverless FinOps framework on AWS that are able to continuously detects cloud resources waste and cost anomalies across different resources type, executes automated remediation according to configured safety boundaries, and produce quantifiable evidence of cost savings without needing manual intervention in cost governance.

## 1.4 Objectives

To achieve the stated project aim, four objectives have been defined. Each of the objectives is structured carefully to be specific, measurable and aligned with the development plan outlined in later section.

### 1.4.1 Design and Architecture

*Figure 1 Architecture Design of Framework*

To design three-layer serverless architecture on AWS, from data collection layer using Cost Explorer API, CloudWatch, AWS Config and Trusted Advisor, Automation Engine layer using EventBridge, Lambda, DynamoDB, SNS, AWS Cost Anomaly Detection (CAD) and CloudFormation, and an output layer using S3 and Amazon QuickSight for visualization. With all these components deployed with least-privilege IAM policies and wrap as a deployable Infrastructure as Code using AWS CloudFormation.

### 1.4.2 Implementation of Detection and Alerting

To implement a combination of AWS Lambda functions with python boto3 SDK, that can detect minimum four categories of cloud resource waste, including idle EC2 instances, EBS volume that are unattached, reserved Elastic IP addresses but unused, and inactive RDS instances. At the same time, AWS Cost Anomaly Detection will be run alongside for ML-based spend pattern analysis, these two parallel paths were narrowed down to Amazon SNS alerting pipeline to deliver categorized anomaly notifications via email and webhook with root cause.

### 1.4.3 Implementation of Automated Remediation and Reporting

To develop an auto-remediation engine with configurable operation modes for dry-run and approval gate scenario that can stop idle compute instances, release unused network resources and apply resource tagging policies, with visualization such as S3 cost report archive and Amazon QuickSight dashboard showing the spend trends, waste categorization and estimated savings over time.

### 1.4.4 Testing, Evaluation and Documentation

To evaluate the framework by simulating cloud waste scenarios with a controlled single-account AWS environment and measure the system performance against the defined metrics including the accuracy of anomaly detection, time-to-remediation, and estimated total cost saved. Furthermore, to produce the completed system architecture documentation and final report for assessment.

## 1.5 Scope 

The scope of this project defines the boundaries, operation limitations, and development constituting the framework. It identifies what the project will accomplish, not address and what are the constraints in academic, financial and technical context where development takes place.

### 1.5.1 Tasks to be Executed

#### 1.5.1.1 Environment Provisioning and Baseline Configuration

Creation and configuration of AWS Free Tier account, enabling the AWS Cost Explorer API, configuration of AWS Config with custom rules for resource compliance, and establishing baseline cost and utilization metrics against thresholds for anomaly detection. Furthermore, for each Lambda function and service integration in the framework, the IAM roles and policies will use least privilege principle.

#### 1.5.1.2 Design and Implementation of Core Lambda Scanner

Minimum of four scanner functions will be developed with Python, using the AWS SDK for Python (boto3). Each of the function will be responsible to evaluate one of the categories of cloud resource waste, such as EC2 instance idle detection when CloudWatch CPU utilization metrics fall below the configured threshold and period, unattached EBS volume detection with AWS Config attachment state evaluation, Elastic IP address waste detection with association state queries via EC2 API, and underutilized RDS instance detection with CloudWatch DatabaseConnections and CPUUtilization metrics. Each of these scanner functions will send their findings to DynamoDB table for history status tracking and grace period enforcement.

#### 1.5.1.3 Construction of Event Scheduling and Alerting Pipeline

Amazon EventBridge scheduled rules will be configured to fire a trigger that will invoke the scanner functions on a preset frequency, such as once or twice a week or month. When a waste has been confirmed to exceed the grace period or threshold, Amazon SNS topic will send out alert notification to the registered email and Slack webhook endpoint. The alert will include the identity of the resource, the waste category and estimated cost impact, in scenario where anomalies were detected by AWS Cost Anomaly Detection, root cause will also be provided.

*Figure 2 Core Automation Pipeline*

#### 1.5.1.4 Development of Auto-Remediation Engine

The Lambda function will receive confirmation of waste findings from DynamoDB and immediately execute the remediation process, the actions to be executed follows the configured operational mode. In dry-run mode, the function will just log the action that would have been taken without executing it. In approval-gate mode, the function will send a confirmation request via SNS and wait for confirmation from the personnel in charge before executing the remediation. While in active mode, the function will execute directly with AWS API call to stop idle EC2 instances, delete unattached EBS volume that have exceeded the grace period, release reserved but unused Elastic IP address, or apply tagging to an untagged resource.

#### 1.5.1.5 Design of Cost Reporting and Visualization Layer

The outcomes of remediation and estimated saving of cost will be formatted as structured JSON records and written into Amazon S3 Bucket, organized by date for query efficiency. Amazon QuickSight is connected to the S3 data source, using the data to render a dashboard showing monthly spend trend analysis, waste detection frequency with resource category, estimated cost savings over time, and anomaly event history.

#### 1.5.1.6 System Evaluation, Documentation and Reporting

A realistic cloud waste scenario is simulated in a controlled AWS environment to validate the detection, alerting and remediation capabilities of the proposed framework. The system performance will be measured with the metrics defined in Objective 1.4.4. A survey will be conducted to minimum of 30 participants from the target user population to gather structured feedback on the framework usability and relevance to real-world cloud cost challenges. All implementation decisions, full-system architecture and recommendations for future reference will be documented in the final report.

### 1.5.2 Constraints

#### 1.5.2.1 Financial Constraints

This project is developed and tested with an AWS Free Tier and low-cost tiers that are available to student accounts. AWS Lambda, DynamoDB, SNS, S3, EventBridge and CloudFormation are all available at nearly no cost within the estimated and expected usage volumes for development and testing. However, AWS Cost Explorer API calls do incur a nominal charge of 0.01 USD for each request, but usage will be controlled during development with caching the API responses. Furthermore, Amazon QuickSight Standard Edition is available for 30-days free trial, the dashboard development will be planned according to it. Finally, the AWS Cost Anomaly Detection does not have any additional charges beyond the Cost Explorer API usage (Amazon, 2026).

#### 1.5.2.2 Environmental Constraints

The framework is developed using a single AWS account, but the primary intention of the framework’s architectural design is its capability to work in multi-account arrangement, with the three-layer serverless designed to extend across AWS Organizations members accounts. However, the evaluation and testing of the system is scoped to one single account environment to control the financial and access constraints in academic context. These decisions will be documented in later chapters of evaluation and acknowledgement for future extension.

#### 1.5.2.3 Technical Constraints

The framework is implemented to only use AWS-native managed services, meaning that there is no involvement for third-party services including FinOps platforms, external monitoring tools or any non-AWS native components. Moreover, the remediation engine is controlled to operate always following the configured safety boundaries, to ensure it doesn’t execute irreversible harmful action without a grace period and, when configured, manual approval confirmation, such as permanently deleting the data-bearing resources like the EBS volumes or RDS snapshots. This specific constraint is a design decision to ensure that the framework is safe for deployment in real-world environments where an unintentional deletion of resources could cause serious production issues.

### 1.5.3 Out of Scope

After consideration of all the constraints, some items are outside the scope for this project. First, this project will not implement cross-account AWS Organizations integration during the evaluation phase, although the architecture is designed and aimed to support this extension. Second, the framework will not provide any web or mobile application as user-interface, because the QuickSight Dashboard and SNS notification channels have already acted as a complete output layer for user’s visualization. Third, this framework will not have any integration with third-party cloud services provider such as Microsoft Azure or Google Cloud as the scope is exclusively limited to only utilizing AWS services. Fourth, this framework will not implement financial forecasting or management beyond the scoped anomaly detection and spend trend visualization with AWS Cost Anomaly Detection and QuickSight. Finally, this framework does not store, process or transmit any personal sensitive private information, all the data that will be handled by the system is solely system-generated AWS resource metadata and cost metrics.

## 1.6 Overview of Investigation Report

Four chapters make up this Investigation Report, and every one of them had to settle something before the chapter following it could sensibly start.

Chapter 1 is where the problem gets started and then bounded. Cloud spending runs away from organizations because provisioning is free to do and nobody ever owns the consequence of it, and the chapter argues that case before an aim is set against it. Four measurable objectives follow on from that, then the scope which states what will be built and what deliberately will not be, along with the potential benefits and the four user groups this framework is written for. Reading only that chapter will be enough for anybody to know what this project is and where its edges sit.

The literature review in Chapter 2 does two separate jobs, and the second one matters more than the first. First, it establishes cloud waste as a documented condition rather than just an assumption, which draws on industry survey data that puts wasted spending between 27% and 32% percent and on academic measurement of real IaaS environments (Leitner & Cito, 2016). Serverless execution, Infrastructure as Code and anomaly detection then all get worked through in turn to justify the technical direction that was taken. Section 2.1.8 is where that chapter really earns its place in the report. Which AWS resources carry a stop verb, and which carry only a delete verb is not something the FinOps literature sets out anywhere at all, and every safety decision in this framework rests on that one distinction. Three existing systems then get examined against a common set of criteria, and the gap that all three of them leave behind is what this project builds into.

Methodology and evidence share Chapter 3 between the two of them. The Incremental Model gets chosen over Waterfall, Scrum and Spiral with the reasoning attached to each of those rejections (Larman & Basili, 2003), and the activities inside every increment are then set out afterwards. A survey then went out to 33 practitioners across the four target groups, and Section 3.3 works through everything that came back. 24 of them said manual cost review does not work where they are, while only seven expressed any comfort at all with the idea of a system deleting a resource of its own authority once a grace period had passed. That one finding ended up shaping the safety model more than anything else in the report did. Fourteen numbered requirements then close that chapter out, and every one of them traces back to the specific question that produced it.

Chapter 4 then closes the report by asking whether the investigation itself went far enough. This chapter argues that the research has gone far enough into three separate areas and admits plainly where it did not. There are two technical gaps that only became visible during the writing and researching then get set out, which is the Cost Anomaly Detection cold start and the single region binding sitting in the scanner design. But both of this carry straightforward fixes that fold into the existing plan rather than having disruption to any part of the schedule.

References follow in APA format after that, and the appendices carry the proposal, the ethics approval, the three supervisory log sheets, the Gantt chart and the respondent demographic profile.

## 1.7 Potential Benefit

### 1.7.1 Tangible Benefits

#### 1.7.1.1 Quantifiable Cloud Cost Reduction

This framework can eliminate the unnecessary expenses by continuously detecting and remediating anomalies like idle EC2 instances, unattached EBS volumes, unused Elastic IP addresses and underutilized RDS instances, which would remain unresolved indefinitely under manual processes. The evaluation phase of this project will demonstrate this benefit by measuring the estimated cost of waste detected and remediated during testing period.

#### 1.7.1.2 Reduction in Mean Time to Remediation (MTTR)

Under manual governance, the average time used from the creation of waste until the remediation taken place could takes weeks. This automation framework is designed to perform detection and remediation of the waste condition within a execution cycle, subjecting with the configured grace period, it can reduce the mean time to remediation from weeks to just hours or less, depending on how the EventBridge interval was scheduled.

#### 1.7.1.3 Deployable Infrastructure as Code (IaC) 

By using CloudFormation, it wraps the architecture of the framework as a reusable and reproducible template that any AWS account holder can deploy and gain full capability of it without manual configuration. This template will become a direct practical utility that provide contribution to the AWS reference architecture.

### 1.7.2 Intangible Benefits

#### 1.7.2.1 Implementation of FinOps for Budget-Constrained Organizations

This framework has enabled the implementation of FinOps for organizations that have low budget or lack headcount to adopt commercial cloud cost management. This is done by demonstrating and proving that a functional cost governance automation system can be constructed with just utilizing AWS-native managed services at minimal cost, it has lowered the baseline of entries to a cloud financial management system and contributes to the culture of cost accountability in cloud engineering.

#### 1.7.2.2 Documented Reference Architecture for Cloud Engineering

This project contributes as a documented, open-source architecture reference with practical integration of AWS services including Lambda, EventBridge, DyamoDB, SNS, Cost Explorer, AWS Config, CloudWatch, Cost Anomaly Detection, S3, QuickSight and CloudFormation, all within a single automation framework. This integration demonstrates the ability of applying knowledge of cloud engineering into the domain of architecture design, serverless computing, infrastructure as code, design of event-driven system, and cloud financial management.

#### 1.7.2.3 Alignment with Environmental Sustainability Goals

Finally, this project also contributes to environmental sustainability, as it reduced the unnecessary energy waste and consumption from the idle cloud resources. Although the carbon reduction reduced from a single deployment of this framework is low to modest, by using CloudFormation that enable it to be scalable and replicable, it allows widespread adoption that the cumulative of the benefit can be significant.

### 1.7.3 Target Users

#### 1.7.3.1 Cloud Engineers and DevOps Teams

The primary target group is the cloud engineers and DevOps teams that are responsible of managing AWS environments in a small to medium-sized organizations. These users usually possess the knowledge and capability to deploy and configure the framework but lacking the time and correct tool for continuous manual cost governance. This framework will assist them with automated detection, alerting and remediation that is integrated directly to their AWS account without needing to use external third-party software.

#### 1.7.3.2 Startups and Small-to-Medium Enterprises (SMEs)

The second target group is startups and small to medium sized company that uses AWS in their operation, as they usually have limited engineering talents and does not have a dedicated cloud financial management tool, thus, it is very easy for cloud waste to accumulates in the development and staging accounts when they provision resources rapidly without a proper decommissioning guidelines. This framework will act as a cost governance safety net for them, which ensure that the waste conditions can be automatically identified and resolved without a FinOps specialist.

#### 1.7.3.3 Educators, Researchers, and Students

The third target group is students and educators in the cloud computing fields. This framework as a fully documented open-sourced architecture system built with AWS-native services, can act as an educational resource for students that are studying for integration of serverless computing, event-driven architecture, and cloud financial management within a working system. Moreover, Educators of cloud computing may also use the framework as a reference for teaching the AWS service integration, principles of Infrastructure as Code, and cloud cost governance concepts in a cloud computing programme.

#### 1.7.3.4 Cloud Architects and FinOps Consultants

The fourth target group is cloud architects and consultants in the FinOps industry that provides advice to the client organizations. The design of the framework allows each component to be further extended, replaced and customized, making it a solid starting point of implementing cost optimization system.

## 1.8 Project Plan

Six weeks covered the Investigation Report in total, running from the twenty second of June through to the third of August. 24 separate tasks fill that span, and Table 1 lists every one of them with the dates recorded against it.

Most tasks are one or two days long and a few of them overlap deliberately, since drafting an objective while the scope is still open costs nothing at all, and writing a chapter overview alongside the first section it describes saves a whole pass later. The one exception to all of that is the survey, and it held thirteen days entirely on its own. Responses arrive whenever respondents feel like sending them back and no amount of planning will shorten that, so the collection window sat deliberately wide while other work carried on around it

Two of the sections finished well out of numerical order and the reason behind that is straightforward enough. Section 1.6 overviews every chapter sitting in this report and Section 1.8 plans the work that produced all of them, so neither one could honestly be written until those chapters existed. Both were therefore drafted at the very end of July once Chapter 4 had already closed. Figure 2 renders that same schedule again as a Gantt chart, with the full version reproduced in Appendix D of this report.

### 1.8.1 Investigation Report Plan

**Table 1 Investigation Report project plan**

| Section | Task Name | Duration | Start Date | End Date | Status |
| --- | --- | --- | --- | --- | --- |
| 1 | Chapter 1 overview and structure planning | 1 day | 22-Jun-26 | 22-Jun-26 | Completed |
| 1.1 | Introduction | 2 days | 22-Jun-26 | 23-Jun-26 | Completed |
| 1.2 | Problem Background | 2 days | 24-Jun-26 | 25-Jun-26 | Completed |
| 1.3 | Project Aim | 1 day | 26-Jun-26 | 26-Jun-26 | Completed |
| 1.4 | Objectives | 2 days | 26-Jun-26 | 27-Jun-26 | Completed |
| 1.5 | Scope | 2 days | 28-Jun-26 | 29-Jun-26 | Completed |
| 1.7 | Potential Benefits | 1 days | 29-Jun-26 | 29-Jun-26 | Completed |
| 2 | Chapter 2 overview and literature map | 1 day | 30-Jun-26 | 30-Jun-26 | Completed |
| 2.1 | Domain Research | 2 days | 1-Jul-26 | 2-Jul-26 | Completed |
| 2.2 | Similar Systems and Works | 2 days | 3-Jul-26 | 4-Jul-26 | Completed |
| 2.3 | Technical Research | 2 days | 5-Jul-26 | 6-Jul-26 | Completed |
| 3 | Chapter 3 overview | 1 day | 7-Jul-26 | 7-Jul-26 | Completed |
| 3.1 | System Development Methodology | 2 days | 8-Jul-26 | 9-Jul-26 | Completed |
| 3.2 | Data Gathering Design | 2 days | 10-Jul-26 | 11-Jul-26 | Completed |
| — | Survey distribution and response collection | 13 days | 12-Jul-26 | 24-Jul-26 | Completed |
| 3.3 | Analysis | 2 days | 25-Jul-26 | 26-Jul-26 | Completed |
| 4 | Chapter 4 overview | 1 day | 27-Jul-26 | 27-Jul-26 | Completed |
| 4.1 | Achievement of the Investigation | 2 days | 27-Jul-26 | 28-Jul-26 | Completed |
| 4.2 | Gaps in the Research and Design | 2 days | 29-Jul-26 | 30-Jul-26 | Completed |
| 4.3 | Concluding Remarks | 1 day | 30-Jul-26 | 30-Jul-26 | Completed |
| 1.6 | Overview of the IR | 1 day | 31-Jul-26 | 31-Jul-26 | Completed |
| 1.8 | Project Plan | 2 days | 31-Jul-26 | 1-Aug-26 | Completed |
| — | Abstract and keywords | 1 day | 1-Aug-26 | 1-Aug-26 | Completed |
| — | References compilation and APA formatting | 1 day | 2-Aug-26 | 2-Aug-26 | Completed |
| — | Appendices assembly and final review | 2 days | 2-Aug-26 | 3-Aug-26 | Completed |

### 1.8.2 Development Plan

The development plan of the framework is structured in five sequential phases, mapped out with estimation of timeframe of 16 weeks from starting to final report submission. Each of the phases are designed to ensure that the core system functions are validated before more features are implemented, sufficient of time is also allocated for evaluation, documentation and final report writing. The full project plan is presented as a Gantt Chart in Section 1.8.3, with a detailed Work Breakdown Structure diagram in Section 1.8.4.

### 1.8.3 Project Gantt Chart – Development Phase

*Figure 3 Project Gantt Chart for Development Phase*

#### 1.8.3.1 Phase 1: Setup and Scoping (Weeks 1 to 3)

Focuses on setting up AWS account and configuration, IAM policy setup, baseline metrics and system architecture design.

#### 1.8.3.2 Phase 2: Lambda Scanner Development (Weeks 4 to 7)

This phase covers Python (boto3) development for idle resource scanner, unit testing and DynamoDB state integration.

#### 1.8.3.3 Phase 3: Alerting and Auto-Remediation (Weeks 8 to 11)

To implement EventBridge schedules, SNS and Slack alerting, and setting the remediation engine safety guardrails.

#### 1.8.3.4 Phase 4: Dashboard and CloudFormation (Weeks 12 to 14)

S3 reporting, Amazon QuickSight dashboards and CloudFormation IaC deployment will be set up by this phase.

#### 1.8.5 Phase 5: Evaluation and Final Submission (Weeks 14 to 16)

Finally, waste scenario testing and metrics analysis will be conducted, and completes final report will be documented and submitted.

### 1.8.4 Work Breakdown Structure – Development Phase

*Figure 4 Work Breakdown Structure Diagram for Development Phase*

# Chapter 2: Literature Review

This chapter will represent the result and findings from the review of literature conducted to support this project. The chapter is separated into three sections, Section 2.1 include the domain research that moves the general domain of cloud computing into a more specific sub-domains, and it also include an additional section that examines the remediation mechanics for each category of cloud waste condition addressed by this framework. Moreover, Section 2.2 will explain three similar systems that were selected from commercial and open-source categories, with each of them analysed with a set of evaluation criteria. Finally, Section 2.3 will present the technical research, identification and justification of the required hardware, software and cloud services for the development.

## 2.1 Domain Research

### 2.1.1 Literature Map

*Figure 5 Literature map for the automated serverless FinOps framework*

The literature that was reviewed inside this chapter spans across four research areas that defines the knowledge domain of this project. Figure 3 is the literature map, showing the progression from the general domain of cloud computing to the four research branches, such as cloud waste and resource management FinOps discipline, serverless and event-driven computing, and anomaly detection with infrastructure as Code. The combination of these four branches is what proves the research gap that this project aimed to address for, which mean that no existing solution has integrated automated waste detection, machine learning-based anomaly categorization, safe automated remediation and IaC deployment together within one single serverless cloud framework.

### 2.1.2 Cloud Computing and the Economics of Elastic Infrastructure

According to National Institute of Standards and Technology, cloud computing is a model that enable convenient and on-demand network access into a shared pool of computing resources that can be easily provisioned and released with minimal effort or interaction (Peter Mell, Timothy Grance, 2011). This definition has set out five essential characteristics, being on-demand self-service, broad network access, resource pooling, rapid elasticity and measured service. The last two of these matters are the most here, because elasticity paired with metered billing is together what makes cloud waste possible at all.

The economic side of cloud computing rests on three new capabilities, which are the appearance of unlimited computing resources on demand, no upfront commitment needed from the cloud user, and the ability to pay for resources on a short-term basis (Armbrust et al.., 2010). Organizations can then size their spending against real demand instead of guessing at a peak that may never arrive. The same source also warned that new operational risk arrives alongside flexibility, because individual engineers now make the provisioning decision and the old financial gatekeeping is gone.

That warning turned out to be right in practice, and the reason for it is not complicated. Traditional infrastructure needed capital approval, physical installation and lead times of several weeks, and all of these acted as a governance mechanism without anyone designing them to be one, while cloud provisioning today only needs a single API call. The result is that the marginal cost of provisioning one more resource is basically zero, but the total cost of unmanaged provisioning has no ceiling at all (Patros et al., 2024). Without any provisioning left in the process there must be automated lifecycle governance put in its place, otherwise the resources will just keep piling up on the bill month after month.

Amazon Web Services (AWS) holds the biggest share of the public cloud infrastructure market today. The AWS service catalogue started in 2006 with Simple Storage Service and Elastic Compute Cloud and has since grown into a full platform covering compute, storage, database, networking and analytics (Wittig & Wittig, 2023). This has act as the main advantage AWS has compared to other providers, but it also adds a lot to the governance difficulty at the same time, because every extra service will comes with its own billing dimensions, configuration settings and also its own kinds of waste, and there is no single dashboard in the platform that shows waste across all of them together.

### 2.1.3 Cloud Waste, How Common It Is and the Evidence For It

Cloud waste means the money spent on cloud resources that never come back, and do not bring any business value. For example, resources that are provisioned but idle, resources that are bigger than what the workload needs, and resources that were abandoned but never got decommissioned, all counted as cloud waste. Each cloud waste is a different condition with different technical signatures, which means each of them need different remediation methods, and these are covered one by one in Section 2.1.8.

The evidence for common cloud waste has come out consistently across all the industry surveys. A survey of 753 cloud decision-makers found that respondents estimate 27% to 32% of their cloud spend is wasted, and the same survey found organizations went over their planned cloud budgets by 15% on average in the year before. This waste figure has stayed at roughly the same level in every yearly version of the survey since 2019, which shows the problem was not fixed by cloud management tools getting better.

Only 49% of surveyed organizations have put any kind of automated cloud cost optimization in place, and the rest still rely on manual review or on nothing at all (CNCF, 2023). The same survey also found that organizations with under 500 employees are much less likely to have automated cost governance than the bigger enterprises. This backs up the small to medium-sized enterprise focus of this project, since the organizations with the least capacity to manage cloud cost manually are also the ones least likely to have automated it.

Academic work on cloud resource utilization backs the industry numbers up, as public IaaS cloud environments show heavy and long-lasting under-utilization of the compute capacity that was provisioned in the first place (Leitner & Cito, 2016). The measurement in that work ran across several providers and several instance families, and what it found is that sustained low utilization is not some unusual event but is a normal feature of a cloud environment that nobody is managing.

Workload traces from a large production cluster show that resource reservations went well over the actual usage for the whole observation period, and the gap between what was requested and what was consumed was the main source of the inefficiency (Reiss et al., 2012). Cluster scheduling and a public cloud bill are different problems, but nothing is correct for an oversized reservation in either one of them.

Six weeks of a forgotten instance costs six weeks of money and there is no refund at the end of it. Manual review only catches the thing at whatever interval the review happens on, and for most organizations that interval is the monthly billing cycle. Automation is the obvious way past that, and this is where the time-to-remediation metric in the project objectives comes from.

### 2.1.4 Cloud Financial Management and the FinOps Discipline

Engineering, finance and business usually look at a cloud bill in a different way, and FinOps exists because somebody must make those three into an agreement. According to the FinOps Foundation (FinOpsFoundation, 2026), FinOps was defined as an operational framework and cultural practice that maximizes the business value of cloud, it enforces timely data-driven decision making and creates financial accountability with collaboration between teams. Cloud Financial Management is the longer name for it but rarely does anybody use it.

Inform, Optimize and Operate is how the lifecycle gets divided, and the division keeps repeating rather than finishing (Fuller & Storment, 2023). Inform is the visibility work, collecting spend records across the account and answering where the money went and who spent it. Optimize means acting on what the visibility turned up, so waste elimination, rightsizing, and buying whatever commitment discounts make sense. Operating is where the whole thing either sticks or falls apart, because optimization must become something the environment does by itself instead of something a person remembers to do every month

Cost Explorer, CloudWatch and AWS Config supply the Inform work in this framework. Lambda scanners and CAD do the Optimize part, and EventBridge scheduling with the remediation engine does Operate. So, the three-layer design used by this framework is not just an arbitrary choice made for convenience, it follows the shape of the FinOps discipline itself, which is also why the layers were drawn that way in the architecture rather than some other way.

Resource tagging comes up again all through the FinOps literature. Tagging that is missing or inconsistent is the most common thing blocking cost allocation and accountability, because an untagged resource cannot be linked back to a team, a project or a cost center, and so nobody can be made responsible of it (Fuller & Storment, 2023). This is the reason automated tag enforcement was included as one of the remediation actions in this framework. Adding a cost-allocation tag onto an untagged resource is a fix on its own and it also unlocks every other kind of governance that comes afterwards.

The FinOps maturity model sorts of organizational capability into three levels called Crawl, Walk and Run (FinOpFoundation, 2026). At Crawl an organization only has basic cost visibility and everything it does is manual and reactive. At Walk there is allocation, budgeting and some amount of automation, and at Run the cost governance is fully automated and sits inside the engineering workflow itself. Moving an organization from Crawl to Walk without needing to hire FinOps staff is what this project aims at.

### 2.1.5 Serverless Computing and Event-Driven Architecture

Serverless computing, delivered through Function as a Service platforms like AWS Lambda, is an execution model where the cloud provider handles the provisioning, scaling and lifecycle of the compute resources, and the consumer only pays for the actual execution time of the function instead of paying for reserved capacity. Three things separate this model from normal cloud hosting, being the split between computation and resource allocation, the shift of operational responsibility to the provider, and a billing model where idle capacity costs nothing. (Jonas et al., 2019).

In scenario where the monitoring system was put on a normal EC2 instance, that instance will charge for twenty-four hours a day just to do work that only takes a few seconds a day, which is exactly the waste condition this framework exists to find. Serverless removes that problem completely, the Lambda functions in this framework only charge for the milliseconds they run, so the running cost of the monitoring is almost nothing. The fit between what this framework does and how it is built is a real design reason and not just convenience.

The ideal serverless workload is event-driven, stateless, short and sporadic (Baldini et al., 2017), and this describes the scheduled scanning and event-triggered remediation pattern of this framework almost exactly. The same source also lists the limits of the model, becoming the cap of the execution duration, the cold start latency and the difficulty of keeping the state between separate invocations.

Function instances are just temporary, and they can be created or destroyed between invocations, so nothing can be kept in function memory across executions and any state the logic needs must go into an external managed service (Eyk et al., 2018). Thus, Amazon DynamoDB is chosen as the state layer to be used here because exactly that reason, sitting outside the functions themselves. Every scanner function will write what it found into DynamoDB, which is what allows and make the grace period logic work, even though the functions themselves remember nothing. The grace period logic is the rule that a resource must be seen in a waste condition across multiple scan cycles in a row before it’s remediated.

Event-driven architecture as a wider idea is about producing, detecting and consuming events that represent state changes inside a system. What separates it from request-response architecture is that the producer and the consumer are decoupled, meaning the producer sends an event out without knowing which consumers will pick it up or whether any will at all (Michelson, 2006). Amazon EventBridge is the managed version of this on AWS, giving an event bus that routes events between AWS services, custom applications and third-party SaaS providers based on rules.

EventBridge is doing two separate jobs inside this framework. As a scheduler, the EventBridge rules call the scanner Lambda functions on a set cadence, which is a polling model. As an event router, it leaves the door open for this framework to later react to real-time AWS service events instead, things like an EC2 instance changing state or an AWS Config rule going non-compliant, which would move the whole thing from polling to true event-driven detection. This was left in as a deliberate design property rather than something accidental, and it is written up in the conclusion of this report as a direction for future work.

### 2.1.6 Infrastructure as Code and Deployment Reproducibility

What this project delivers is a deployable configuration framework and not a custom application, and that depends completely on Infrastructure as Code (IaC), because IaC is what makes the framework reproducible and transferable to another organization account.

Infrastructure as Code means defining and provisioning infrastructure through machine-readable definition files instead of through manual configuration or clicking around in a console. Three core principles sit behind it (Morris, 2021). Infrastructure definitions should be reproducible, so that applying the same definition twice gives back the same result every time. Systems should be disposable, so that any component can be destroyed and rebuilt again without anything being lost in the process. And infrastructure changes should go through the same review, testing and version control that application software already goes through.

Reproducibility and cutting down configuration drift are the two main reasons organizations adopt IaC, though the lack of mature testing practice for infrastructure code is still an open problem (Guerriero et al., 2019). Configuration drift means the gap between the documented intended state of a system and the state it is actually in. Somebody disables a scheduled scan by hand, or moves a threshold, or strips an exclusion tag off a resource, and no record of any of it exists anywhere afterwards.

Security misconfiguration inside IaC definitions has not been researched enough, and infrastructure definitions very often carry excessive permission grants that would have been questioned much harder if a person was setting them up by hand (Rahman et al., 2018). Every IAM role and policy written into the CloudFormation template for this project follows least privilege. Each Lambda function gets only the API permissions its own job needs, written down in the template rather than left implicit.

AWS CloudFormation is the native IaC service on AWS, with a declarative template in YAML or JSON that defines and provisions the AWS resources as one managed unit called a stack (AWS, 2026). The reasoning for picking CloudFormation over HashiCorp Terraform and Pulumi is set out later in Section 2.3.

### 2.1.7 Anomaly Detection in Cloud Cost and Usage Data

This framework has two detection mechanisms working together, the rule-based threshold checks inside the Lambda scanner functions, and the machine learning anomaly detection from AWS Cost Anomaly Detection (CAD).

Anomaly detection on its own is an old and well-studied area. Anomalies are patterns in data that do not match a well-defined idea of normal behaviour, and there are three types of them (Chandola et al., 2009). Point anomalies are where one single data instance is unusual against the rest of the data. Contextual anomalies are where a data instance is unusual inside a specific context, usually a time-based one, but is perfectly normal on its own. Collective anomalies are where a group of related data instances together is unusual against the dataset even though not one instance in that group is unusual by itself

All three of these maps straight onto cloud cost without any modification. One day of unexpectedly high compute spend is a point anomaly. High data transfer charges over a weekend or outside business hours is a contextual anomaly, because the same number during a busy weekday would mean nothing at all. A slow steady climb in total spends across several services over a few weeks, where no single day ever crosses a threshold, is a collective anomaly.

A budget alert will fire when monthly spend goes past a fixed number, meaning that it will catch a big anomaly, but it will not catch a slow climb that stays under the number, and it will also not catch unusual spend where if the raw value looks fine. The threshold approaches perform a lot worse on contextual anomalies when compared to algorithms that detect around the data point (Ahmad et al., 2017). So, threshold detection simply cannot see two of the three kinds, and that is the whole argument for not relying on it alone.

Moreover, machine learning over the past cost and usage records is what AWS Cost Anomaly Detection brings to that gap, it will check the spending across service, linked account, region and usage type, and then giving the root cause attribution that shows which dimensions caused the anomaly (AWS, 2026). It costs nothing extra and it publishes onto Amazon SNS directly, so it can plug into the alerting pipeline this framework already has.

The rule-based Lambda scanners will find structural waste, so an unattached EBS volume or an idle EC2 instance, can be spotted by just reading the resource configuration and the utilization directly. CAD finds spend pattern changes that resource-level inspection would never see, like a jump in API request volume or a service getting switched on that was never used before. Both are kept in the design because each one misses exactly what the other one manages to pick up.

### 2.1.8 Cloud Waste Conditions and Their Remediation Mechanics

Stopping an EC2 instance and deleting an EBS volume are not two versions of the same action, whatever the general FinOps literature suggests by treating remediation as one single idea. One pauses a meter and keeps everything sitting on disk, the other destroys the resource outright and there is no way back afterwards. That split governs how an automated engine must behave and it gets hidden every time remediation is written about in the singular.

What switches a meter off depends entirely on what switched it on, and AWS is not consistent about this from one service to the next. Running state is what an EC2 instance meters on, so the charge tracks nothing more than whether the hypervisor is holding that instance in memory at the time. Provisioned capacity is what an EBS volume meters on instead, and it does not care in the slightest whether anything is attached to it or reading from it. Elastic IP billing is stranger again, because an address charges while it sits unassociated and then stops once it is doing something, which is backwards from what most engineers expect the first time they see it. NAT Gateways meters per hour from the moment of creation with data processing charged on top of that.

Only EC2 and RDS hand back an API call that suspends the charge and leaves the resource sitting there intact for later. EC2 instances backed by EBS support StopInstances, the compute charge ends there, the root volume stays exactly where it was, and a wrong decision gets undone by starting the thing up again. StopDBInstance does the same job over on RDS, with one caveat covered further down. Both are reversible, which is the entire reason this framework is willing to run them automatically after only a short grace period.

Nothing else in scope has any pause at all, and this is where automated remediation stops being a convenience and starts being a risk. An orphaned EBS volume keeps billing for its provisioned gigabytes whether anything is attached to it or not, and CreateSnapshot followed by DeleteVolume is the only mitigation that exists. An unassociated Elastic IP keeps billing hourly for doing absolutely nothing until ReleaseAddress takes it away. Idle NAT Gateways, idle load balancers, orphaned snapshots and unattached network interfaces all sit in the same position, charging quietly with no stop verb anywhere in the API for any of them. Deletion is permanent, and the engine treats every one of these as permanent.

RDS is the awkward one of the two of them and it needs a note of its own here. AWS restarts a stopped RDS instance automatically after seven days so it can apply pending maintenance (AWS, 2026). A stop action on RDS is therefore only a pause of one week and not a fix. This framework keeps stopping RDS instances tracked in DynamoDB, checks them again on every scan, and reapplies the stop when the instance comes back up still idle. If the same instance keeps returning across several cycles, then snapshot-and-delete gets offered through the approval gate.

Instance-store backed EC2 instances break that very same pattern in the other direction entirely. No StopInstances call works on them at all, because the storage is physically attached to the host and terminating the instance wipes it. This framework never auto-remediates that instance class under any setting whatsoever, and it never will. The check is hard coded in the remediation function so no configuration mistake can switch it on.

Table 2 lists out every waste condition this framework handles, together with the detection signal for it, the remediation operation available for that resource type, whether that operation can be undone afterwards, and the safeguard this framework applies to it.

**Table 2 Waste conditions, remediation mechanics and applicable safeguards**

| Waste condition | Detection signal | Remediation operation | Stop available | Reversible | Framework safeguard |
| --- | --- | --- | --- | --- | --- |
| Idle EC2 instance (EBS-backed) | CloudWatch CPUUtilization under threshold across observation window | StopInstances | Yes | Yes, restarts with root volume kept | 7-day observation window, exclusion tag honoured, dry-run by default |
| Idle EC2 instance (instance-store backed) | Same as above | TerminateInstances only | No, stop not supported on instance-store root | No, ephemeral storage lost | Alert only, never auto-remediated, flagged for manual review |
| Unattached EBS volume | AWS Config ec2-volume-inuse-check returns NON_COMPLIANT | CreateSnapshot then DeleteVolume | No, there is no stop operation | No | Snapshot taken before deletion, 30-day grace period, approval gate |
| Unassociated Elastic IP address | DescribeAddresses returns no AssociationId | ReleaseAddress | No | No, the address cannot be recovered once released | 7-day grace period, check that the address is not used in DNS |
| Idle RDS instance | CloudWatch DatabaseConnections at zero and CPUUtilization under threshold | StopDBInstance for now, or CreateDBSnapshot then DeleteDBInstance permanently | Partly, stop works but AWS restarts it after 7 days | Stop can be undone, deletion cannot | Stop first, escalate to snapshot-and-delete only through approval gate |
| Unused NAT Gateway | CloudWatch BytesOutToDestination at or near zero | DeleteNatGateway | No, there is no stop operation | No, a new gateway gets a new IP | Alert only by default, deletion needs approval gate, high hourly cost shown in alert |
| Idle Application or Network Load Balancer | CloudWatch RequestCount or ActiveFlowCount at zero | DeleteLoadBalancer | No | No | 14-day grace period, target groups checked for healthy registered targets |
| Orphaned EBS snapshot | Snapshot older than retention threshold and source volume gone | DeleteSnapshot | No | No | Retention policy configurable, snapshots referenced by an AMI excluded automatically |
| Unattached Elastic Network Interface | DescribeNetworkInterfaces status is available | DeleteNetworkInterface | No | No | Interfaces managed by AWS services excluded, 7-day grace period |
| Untagged resource of any type | Required cost-allocation tag key missing | CreateTags applying the default tag | Not applicable | Yes, it only adds and destroys nothing | Runs automatically, no grace period needed since nothing is destroyed |
| CloudWatch log group with no retention set | DescribeLogGroups returns null retentionInDays | PutRetentionPolicy | Not applicable | Partly, the setting can be changed back but expired logs cannot | Conservative default retention, existing logs past retention flagged before the policy applies |

Two things follow on from what the table sets out across the eleven conditions. Only two of the eleven conditions reverse, so an engine written on the assumption that mistakes can be undone would eventually cause an unintentional deletion of something still in use. And NAT Gateways show the cost against risk problem clearly, since they are expensive per hour but deleting one hands out a new IP address on recreation, which breaks allowlists downstream. NAT Gateways therefore stay alert-only by default in this framework unless somebody goes and approves the deletion.

Tag enforcement is the odd one out of all of them because it only ever adds something rather than taking anything away. Writing a tag onto a resource destroys nothing and removes no capability from it, so that one runs the moment detection fires with no grace period standing in front of it at all.

## 2.2 Similar Systems and Works

### 2.2.1 Selection of Similar Systems and the Evaluation Criteria

Three systems were picked, one from each category of solution that exists in this space, so a commercial multi-cloud platform, an open-source policy tool, and a serverless solution published by the vendor. One from each category covers the ground properly without spreading the analysis too thin across them.

The qualification across all three of them is whether the system fixes anything or only writes a report about it, and if it does fix things, what stops it from fixing the wrong thing. That question decides more than any other in the comparison below. Close behind sits the question of where the system runs, because a platform that ships billing metadata off to a vendor is a different proposition from one that never leaves the account, and in a regulated sector it may not be a proposition at all. Detection breadth comes into it too, meaning how many waste conditions get found and whether anything beyond the threshold check is involved.

Then there are the practical ones. Infrastructure of the system needs to keep itself running, whether it was Infrastructure as Code to deploy the whole thing as a single artefact, or the licensing with the infrastructure spending, which are matters a lot more to a small organization than to an enterprise. Cost reporting is the last one, and it gets asked because if a tool that saves money do not show much how much was saved is a hard thing to justify keeping.

### 2.2.2 System 1, CloudHealth by VMware, a Commercial Platform

Reporting and allocation are where CloudHealth is genuinely very strong, which is why it still holds the enterprise market. For example, a large organization with a complicated internal structure and real chargeback requirements gets cost attribution well past anything the native AWS tooling can manage. Multi-cloud coverage across AWS, Microsoft Azure and Google Cloud Platform is real rather than marketing, producing normalized views over mixed estates (VMWare, 2026). It is well established, with a lot of enterprise customers behind it and proper support to go with them. VMware Tanzu CloudHealth is the current product name.

Billing data arrives through the AWS Cost and Usage Report and everything after that happens on VMware infrastructure, not the customer account. Cost allocation in the dashboard can be either separated by business unit, by project, or by any tag, and a policy engine that fires notifications off whatever condition that they defined. Rightsizing recommendations come out of historical utilization data. Access is set up through cross-account IAM roles, and the billing and configuration metadata will get copied out to be analyzed on the vendor side.

However, there are still three limitations that stack up. The first one being the external SaaS model, which it will copies cloud billing and configuration metadata into a third-party platform, and it brings data residency questions that required a security review and might not even pass the regulated sectors at all. Secondly is the price, Enterprise licensing runs on a percentage of cloud spend or follow a contract, and these two would not work for organization with a small bill, which puts the platform out of reach of the exact users this project is planned for. Thirdly, and this is the most important thing that CloudHealth only advises. The platform will tell the engineer what to fix and the fix itself is still a manual job that a person carries out, so the manual intervention problem this project started from did not actually go away with CloudHealth in place, but it just becomes a version of the same problem with better information.

### 2.2.3 System 2, Cloud Custodian, an Open-Source Policy Engine

Out of everything reviewed here, Cloud Custodian is the closest to what this project is doing. The policy-as-code approach let waste conditions be written down precisely, and the action set already covers everything needed for the conditions in Table 2. It is properly open source under Apache 2.0 so there is no licensing cost, and it runs entirely inside the account it was deployed into with nothing leaving. The community around it is active, the documentation is good, and the Lambda deployment mode already proves that serverless policy execution is a workable idea. Capital One built it originally and the Cloud Native Computing Foundation now holds it as an incubating project (CNCF, The Path to a Well Managed Cloud, 2024).

Policies get written in YAML, naming a resource type such as ec2 or ebs, then filters over resource attributes or CloudWatch metrics, then actions to run on whatever those filters caught. Stop, terminate, delete, tag and notify are all available as actions. Python underneath, a command line on top, and three clouds supported with AWS being much the most mature of them. Running the policies happens either by hand, or on a schedule off a host system, or as Lambda functions triggered by CloudWatch Events.

However, there are four limitations weighing against all of that, and together they are the reason Cloud Custodian was not simply adopted for this project instead of building something. First, detection is rule-based only, nothing in it runs machine learning over the spend at all, so the time-dependent and grouped anomalies from Section 2.1.7 stay invisible to it forever. Second, no cost reporting or visualization comes built in, so the tool acts on a resource without ever saying how much money that action saved. Third the host problem. Although Lambda deployment mode does exist, the default and best documented way of running Cloud Custodian need a host system to execute the policies on a schedule, so somebody has to provision that host, maintain it and pay for it, which is an odd thing to accept from a cost reduction tool. Fourth, Cloud Custodian is a general governance engine and not a FinOps tool, so it gives the enforcement mechanism but not the safety model of grace periods, snapshot-before-delete and approval gating that safe cost remediation needs. Those controls can be built inside the policies by hand, but they are not there by default, which leaves the whole burden of safe design sitting on whoever writes the policy.

### 2.2.4 System 3, AWS Instance Scheduler, a Vendor Serverless Solution

AWS Instance Scheduler is a solution published by AWS that starts and stops EC2 and RDS instances on a defined schedule (AWS, Instance Scheduler on AWS, 2026). It comes packaged as a CloudFormation template and is built on AWS Lambda, Amazon DynamoDB and Amazon EventBridge.

Instance Scheduler works by checking resource tags against the schedule definitions held in DynamoDB. An administrator defines named schedules with operating periods, for example weekdays from 08.00 to 19.00 in each time zone, then tags each resource with the schedule that governs it. A Lambda function called at regular intervals by EventBridge checks each tagged resource against its schedule and fires the start or stop API calls.

The architectural pattern here is directly relevant to this project, and it validates several of the design decisions taken, first because it is fully serverless so the running cost of it is tiny. The whole thing ships as a CloudFormation template, the same Infrastructure as Code deployment model this framework uses. It uses DynamoDB for state and configuration just the same, EventBridge for scheduling just the same, and being published by AWS itself it is well documented, maintained and free to use.

But Instance Scheduler is deliberately narrow, and that narrowness is exactly its limitation here. The solution does no detection at all, it never checks whether a resource is idle, underused or abandoned, it only follows the schedules an administrator wrote and tagged. Anything sitting idle outside its scheduled hours will get stopped, but the same resource sitting idle during its scheduled hours will keep running forever. It only handles EC2 and RDS, so unattached EBS volumes, unassociated Elastic IP addresses, orphaned snapshots and everything else in Table 2 are outside it. It gives no anomaly detection, no cost reporting and no way at all of quantifying what got saved. It also depends completely on tagging being correct and consistent, and untagged resources are exactly the ones most likely to have been abandoned and forgotten in the first place, so the resources that need governance the most are the ones it cannot see.

### 2.2.5 Comparative Analysis

Table 3 puts the three reviewed systems against the criteria from Section 2.2.1, with the proposed framework included for comparison.

**Table 3 Comparison of the reviewed systems against the criteria**

| Criterion | CloudHealth | Cloud Custodian | AWS Instance Scheduler | Proposed framework |
| --- | --- | --- | --- | --- |
| Deployment model | External SaaS | In-account | In-account | In-account |
| Rule-based detection | Advisory only | Yes, broad | None | Yes, four categories |
| Machine learning detection | No | No | No | Yes, through CAD |
| Remediation | Advisory only | Yes | Schedule only | Yes, tiered safety |
| Safety controls | Not applicable | Policy author writes them | Not applicable | Built in |
| Operational overhead | Vendor-managed | Needs a host | Fully serverless | Fully serverless |
| IaC deployment | No | Policies only | Yes | Yes |
| Cost of adoption | High | Free plus host cost | Free | Free tier |
| Cost reporting | Yes | None | None | Yes, S3 and QuickSight |
| Conditions covered | Broad, advisory | Broad | EC2 and RDS | 11 from Table 1 |

### 2.2.6 Conclusion of the Similar Systems Analysis

All three of the systems above are good at the job they were built for, however not one of them covers the problem set out in Chapter 1.

CloudHealth has very strong reporting and allocation, but it does not remediate anything, it runs as external SaaS with the data residency issues that brings, and the pricing shuts out smaller organizations on a tight budget. Cloud Custodian does rule-based detection and remediation inside their own AWS account for free, but it carries no anomaly detection through machine learning, no cost reporting or savings quantification, it needs either host infrastructure or manual Lambda packaging, and it hands the entire safety design problem to the policy author. AWS Instance Scheduler shows the serverless CloudFormation pattern working well but it detects nothing, covers only two resource types, and needs a tagging discipline that abandoned resources do not have.

Nothing reviewed here puts in-account serverless execution, dual detection with scanning plus machine learning, remediation that separates reversible actions from permanent ones, Infrastructure as Code deployment as one stack, and cost reporting together in a single system. That is the gap this framework was written for, and the comparison above is where the reasoning behind each of its design choices came from.

## 2.3 Technical Research

### 2.3.1 Approach Towards Technology Selection

Only the technologies selected for the building appear below, not a survey of everything available. Where a choice was made between competing options the comparison is given briefly to show why the decision went the way it did.

### 2.3.2 Hardware Requirements

This framework runs entirely on AWS-managed serverless services, so it needs no dedicated hardware of its own. All the computation happens in AWS Lambda, all the state sits in Amazon DynamoDB and Amazon S3, and all the scheduling is in Amazon EventBridge, meaning no server, virtual machine or container is ever provisioned for this framework.

Only the development workstation remains as a hardware requirement, and Table 4 gives the specification for it.

**Table 4 Hardware Requirements**

| Component | Specification | Reason |
| --- | --- | --- |
| Processor | Dual-core x86-64 or ARM, 2.0 GHz or above | Code editing and CLI work only, nothing heavy runs locally |
| Memory | 8 GB minimum, 16 GB better | IDE, browser Console and SAM CLI running together |
| Storage | 50 GB free | Repository, Python environment, AWS CLI and SAM CLI |
| Operating system | Windows 11, macOS 13 or newer, Ubuntu 22.04 LTS | All the tooling works on all three |
| Network | Stable broadband | Every test runs against live AWS services |

### 2.3.3 Cloud Services Selected

AWS Lambda is the compute layer carrying all the detection, remediation and reporting logic. Lambda was picked over EC2 or containers for three reasons that come from Section 2.1.5. First being that the workload profile, short and sporadic and event-triggered, matches what serverless is good at. Secondly the consumption-based billing keeps the running cost of this framework near zero, which matters because a waste-reduction system must not be a waste condition itself. Thirdly Lambda takes the patching, scaling and availability work away, which a server-based build would have needed. The Python 3.12 runtime is used for its current long-term support and its faster startup compared to the older Python runtimes.

Amazon EventBridge does the scheduled invocation of the scanner functions, and later it will also do event-driven invocation from AWS service events. Scheduled rules cost nothing, and EventBridge already being wired into the AWS service event catalogue is what gives this framework the upgrade path from polling to event-driven that was described earlier.

Amazon DynamoDB holds the state for scanner findings, grace period tracking, remediation history and framework configuration. DynamoDB was picked over a relational database because of the access pattern involved, every operation is a key-based read or write against a known resource identifier and there are no joints or complex queries anywhere. On-demand capacity mode also means the cost drops to zero when this framework is idle, and the free tier gives 25 GB which is far more than this framework needs.

Amazon SNS distributes the alerts out to email subscribers and to a Slack webhook endpoint. The publish-subscribe model means one published call from the remediation function reaches every subscriber at once, and SNS is already supported as a target for AWS Cost Anomaly Detection subscriptions, so both detection mechanisms end up feeding the same alerting pipeline.

The AWS Cost Explorer API gives programmatic access to the cost and usage data, which is how this framework attributes cost to a specific resource and works out what a waste condition is costing. The API charges per request, and this framework keeps that down by caching responses in DynamoDB and batching resource queries together wherever the grouping options allow it.

AWS Cost Anomaly Detection does the machine learning spend anomaly detection and the root cause attribution, as covered in Section 2.1.7. It was chosen over building a custom anomaly detection model because it is purpose-built, maintained by AWS and free, while a custom model would have needed training data, deployment infrastructure, ongoing maintenance and inference cost, and there is no evidence it would detect better for this job.

AWS Config records configuration state continuously and evaluates that state against a set of rules. This framework uses the managed rule ec2-volume-inuse-check for finding unattached EBS volumes, and it uses the Config resource inventory to add configuration context into the alert notifications.

Amazon CloudWatch supplies the utilization metrics that all the idle detection depends on, so CPUUtilization for EC2 and RDS, DatabaseConnections for RDS, RequestCount and ActiveFlowCount for the load balancers, and BytesOutToDestination for the NAT Gateways. CloudWatch also takes in the execution logs coming out of this framework itself, which is what gives the operational visibility over whether a scan ran or not.

Amazon S3 will hold the cost report archive, which stores the findings and remediation records under a date-partitioned key prefix so the visualization layer can fetch them by time range efficiently. S3 was picked instead of DynamoDB because it costs less for an append-only analytical access pattern and because QuickSight can also read from it natively.

Amazon QuickSight is selected as the cost visualization dashboard, it will read from the S3 report archive to draw the spend trend, the waste categorization and the cumulative savings. However, there is a contingency to be noted here, QuickSight Standard Edition will only give a 30-day trial, so if the evaluation phase past that window, a substitute dashboard in HTML with the Chart.js library reading the same S3 data will be built instead.

Finally, AWS CloudFormation will wrap this whole framework up as a deployable Infrastructure as Code stack, and it was picked instead of Terraform and Pulumi for three separate reasons. First, it is native to AWS so there is no extra tooling to install, no state backend to configure and no separate provider authentication beyond normal AWS credentials. Second it supports the AWS-specific resource types of this framework needs, including AWS CE AnomalyMonitor and AWS CE AnomalySubscription, so the Cost Anomaly Detection configuration lives in the same stack as everything else. Third it costs nothing at all to use in the first place, which the other two cannot claim.

### 2.3.4 Development Software and Tooling

Table 5 lists the development software selected for building this framework, with the reason behind each one.

**Table 5 Development software selection**

| Software | Version | Purpose | Reason |
| --- | --- | --- | --- |
| Python | 3.12 | Lambda functions | Native Lambda runtime, mature boto3, current LTS |
| boto3 | Latest stable | AWS API calls | Official SDK, already inside the Lambda runtime |
| Visual Studio Code | Latest stable | Development environment | Python support plus the AWS Toolkit extension |
| AWS Toolkit for VS Code | Latest stable | AWS work in the IDE | Lambda invocation, log viewing, stack management |
| AWS SAM CLI | Latest stable | Local testing | Runs functions locally with fake EventBridge payloads |
| AWS CLI v2 | Latest stable | Command-line AWS work | Stack deployment and test scenario setup |
| Git and GitHub | Latest stable | Version control | Source control for functions and templates (Morris, 2021) |
| pytest | Latest stable | Unit testing | Standard framework, mocks boto3 clients |
| moto | Latest stable | AWS mocking | Tests boto3 calls without hitting live AWS |

# Chapter 3: Methodology

Chapter 3 sets out how this project will be built and how the data behind it gets collected. Section 3.1 covers the system development methodology chosen, the reasoning behind picking that one over the others that were considered, and what happens inside each phase of it once work begins. Section 3.2 covers the data gathering design, meaning the techniques chosen, the informed consent form put in front of every respondent, the questionnaire itself, and how the respondents will be reached.

## 3.1 System Development Methodology

### 3.1.1 Introduction

A methodology decides the order work that gets done in and what counts as finished and getting that wrong on a final year project is expensive, because there is one deadline, one developer, and no room at all to restart halfway through. The framework described in Chapter 1 has five phases already mapped against four objectives, and the methodology must fit that shape rather than fight it.

Three constraints shape the choice here, and none of them are negotiable. Work is done by one student with no team to parallelize anything across, and the scope is fixed by the objectives so it cannot grow later. The AWS environment is live from week one, which means every increment gets tested against real services instead of against a simulation of them.

### 3.1.2 Methodology Choice and Justification

The Incremental Model was selected for this project, meaning development runs as a series of increments, each one carrying its own requirements, design, build and test activity, and each one ending with a working piece of the system that did not exist before that increment started.

Waterfall was considered first and was rejected on one specific ground. Requirements, design, implementation and testing all run as one single pass with no going back, and nothing executable exists at all until late in the process (Atlassian, 2026). A FinOps scanner cannot be validated on paper at all, since detection thresholds only ever prove themselves against real CloudWatch metrics coming off a genuinely idle instance. Finding out in week fifteen that the EC2 idle threshold produces false positives would leave no time whatsoever to fix it.

Agile Scrum was the second candidate, and it fails on staffing rather than on merit. Sprints, daily stand-ups, a product owner and a scrum team are all core to how Scrum works (Beck et al., 2001), and none of those roles exist anywhere on a solo project. Running Scrum with one person means running every ceremony against nobody, so the parts that make Scrum work are exactly the parts that cannot be staffed here.

Spiral was rejected for a completely different reason to the other two. The risk analysis and prototyping required at every single cycle is a heavy overhead (Boehm, 1988), and the risk profile of this project is already decided and small. There is no usage of unknown technology anywhere in it, no external dependency, and even the cost exposure is bound with the AWS Free Tier. That means building a throwaway prototype of a Lambda scanner takes about as long as just building the real one.

Incremental development can produce a working system earlier (Larman & Basili, 2003). Increment two can produce four scanner functions that can genuinely detect waste, so if increment four happens to fall behind schedule, the increments one to three still stand on their own as a defensible deliverable and buffer, and that fallback matters a lot especially for academic deadline. Each of the increments feeds the next one, since the DynamoDB schema written back in increment two is exactly what the remediation engine reads in increment three.

### 3.1.3 Activities and Process Within Each Increment

Requirements, design, build, test and review happen inside every increment, and only the content changes as the work moves along from one increment to the next one.

To decide what counts as waste is the only hard part in increment one, and it is not actually a technical question at all. For example, an EC2 instance sitting at 4% CPU is considered plainly idle in a development account, but when put that same number into production it might just be a scheduler doing exactly the job it was built for. So, the thresholds have been written down as numbers along with an observation window beside them, and they are stored in the designated document where a manager or supervisor can check with them rather than just hidden somewhere inside the code and nobody can see them again. While for the rest of the increment, it just accounts setup, like an IAM policy written for each function and the DynamoDB table keys. The testing at this stage will be calling every role with the minimum policy attached and confirming that the calls which ought to fail failed. Objective 1 closes off once they all do.

Requirements are already settled by the time increment two comes around, so the work will drop straight into boto3 without needing any more scoping (Larman and Basili, 2003). Each scanner will get a unit test built on moto, and the moto will mock the AWS calls so the whole suite stays off the live account and off the bill. All the mocked data proves the logic can handle a metric series correctly and it proves nothing at all about whether the scanner works. For that a genuinely idle EC2 instance goes into the live account, and the scanner either finds the thing, or it does not. Review then means running the scanners across a set of resources where the right answer is already known beforehand and counting how many of them come back correct.

Increment three is the point where a defect stops being merely embarrassing and starts being expensive for somebody. EventBridge scheduling on its own is easy enough to write and just as easy to verify once it is written. The remediation function is neither of those things, because anything wrong inside it goes and deletes something that was never meant to go anywhere. Dry-run therefore gets built first and signed off before approval-gate is written, and approval-gate gets signed off before active mode exists at all. Testing then runs the same way round as the build did. A dry-run test reads the log and checks it describes the action that would have fired had the mode been live. An approval-gate test confirms that nothing moves at all until the SNS reply arrives, and that a timeout on that reply leaves the resource sitting exactly where it was. Active mode gets tested last of all, and only against resources provisioned for the express purpose of being destroyed.

Reporting and packaging share increment four between the two of them. Findings go into S3 under a date-partitioned prefix and QuickSight then reads back out of there. Writing the CloudFormation template early is a waste of effort, since infrastructure code written against components that are still moving underneath will only be rewritten later, so the template comes last. To test it, it will need to deploy the whole stack into a clean account and watch whether the framework runs correctly by itself afterwards, any stack that still needs a manual console click at the end will be considered failing in the increment.

In increment five, the evaluation will need actual waste to evaluate, so the waste gets provisioned deliberately for it, this includes the idle instance, unattached volume, an unassociated address and a database that nobody is querying. Detection accuracy, time-to-remediation and estimated savings will all then get measured against those provisioned scenarios.

## 3.2 Data Gathering Design

### 3.2.1 Techniques Chosen

There are two techniques used here, first is a survey acting as the primary instrument and document analysis act as support from underneath.

The survey is used because the framework makes many claims about what the practitioners need, and those claims cannot just be rested on the developer alone. In Chapter 1 four target user groups were named between them, and they might want different things. Whether if a cloud engineer would let an automated system go and delete an EBS volume is a question only a cloud engineer can answer, and whatever that answer turns out to be changes the default operating mode this framework ships with.

Surveys reach more people than interviews for the same effort and produce data that can be counte. Self-administered instruments also remove the interviewer from the exchange, which matters when the questions ask somebody to admit how much money their organization is wasting (Krosnick, 2017). Interviews were considered as an alternative here and then set aside on coverage grounds. Three interview participants are the guideline minimum, and three practitioners simply cannot represent four distinct user groups that all have different priorities, whereas thirty survey responses spread across those same groups can.

Document analysis is the second technique, and it is not a substitute for the survey in any sense. AWS service documentation, pricing pages and the AWS Cost and Usage Report specification were all read closely to establish the billing triggers set out earlier in Section 2.1.8. Existing tool documentation for Cloud Custodian and for CloudHealth was read the same way to support the comparison set out in Section 2.2. Document analysis works well as a supporting method wherever the documents themselves are authoritative and publicly available (Bowen, 2009), which describes vendor API documentation exactly.

### 3.2.2 Sampling and Recruitment

Purposive sampling is used here rather than the convenience sampling that would be easier. Respondents are selected because they belong to one of the four target groups and not just because they happen to be reachable (Etikan, Musa & Alkassim, 2015). A survey about cloud cost governance answered by people who have never once held an AWS account produces numbers that mean nothing at all.

Each of the four target groups sits somewhere quite different. AWS user group communities and practitioner forums carry the engineers and the consultants between them, while university teaching staff and cloud computing cohorts carry the students and the educators. Startups and SMEs must come through technology community channels and professional networks instead of either. Four groups therefore mean four separate distribution efforts rather than one, and the group sizes are going to come back uneven because of it.

Course mates and friends who happen to fall outside the four target groups are excluded from this outright. That exclusion follows the guideline requirement that data gathering happens with the identified target audience, and it protects the result as well, since a response from somebody with no stake at all in cloud cost adds noise and nothing else to the dataset.

Thirty completed responses is the floor being worked too rather than the target. Unsolicited online surveys will lose most of the people who ever see them (Nulty, 2008), so the distribution must reach a pool several times larger than thirty before thirty will come back. Demographics get recorded during the survey and then reported in Appendix E.

### 3.2.3 Informed Consent Form

The consent form appears on the very first screen of the survey and the respondent cannot reach any of the questions without completing it first. Consent that is informed, freely given and revocable at any point is the baseline expectation for research involving human participants. The full wording of it is reproduced below exactly as the respondent will see it.

*Figure 6 Informed Consent Form in the Survey*

### 3.2.4 Questionnaire Design

The questionnaire has two sections in it. Section A holds six general questions that every single respondent answers, while Section B holds sixteen targeted questions divided across the four user groups, and each respondent only ever sees the four questions belonging to whichever group they selected.

Branching is handled by the very first question in Section A. A respondent who identifies as a cloud engineer never sees any of the questions written for educators, which keeps the instrument short for each individual person while still gathering the group-specific data. Total questions answered per respondent come to ten, being the six general ones and four targeted ones.

Five-point Likert items are used wherever an attitude or a level of agreement is being measured. Perceived usefulness and perceived ease of use are treated as separate constructs throughout, since the two do not move together and a tool can score well on one and badly on the other (Davis, 1989). The wording of question should avoid leading phrasing, double-barreled items asking two things at once, and need to keep technical vocabulary at a level where every group can recognize (Krosnick, 2017). A pilot run with three respondents is conducted before full distribution goes out, and any item that produces confusion during that pilot will get rewritten before anything else is sent.

#### 3.2.4.1 Section A, General Questions

**A1. Which of the following best describes your primary role?**

*(Select ONE option)*

- \[ \] Cloud Engineer / DevOps Practitioner

- \[ \] Startup Founder / SME Technical Lead / Manager

- \[ \] Educator / Academic Staff / Student

- \[ \] Cloud Architect / IT Consultant

- \[ \] None of the above *(Selecting this will end the survey)*

Question A1 asks which description best matches the respondent, with the four target groups as options plus an exit option for respondents outside all four. This question is what drives the branch into Section B further down.

**A2. How are cloud costs currently reviewed within your organization?**

*(Select ONE option)*

- \[ \] No review process in place

- \[ \] Ad-hoc manual review (e.g., when a bill looks higher than expected)

- \[ \] Scheduled manual review (e.g., weekly or monthly billing reviews)

- \[ \] Automated tooling / Cost management software already in place

Question A2 asks how cloud cost currently gets reviewed inside the respondent organization, offering options that run from no review at all, through ad hoc manual review and scheduled manual review, up to automated tooling already being in place.

**A3. Approximately what percentage of your total AWS monthly spend do you estimate is wasted (unutilized or underutilized resources)?**

*(Select ONE option)*

- \[ \] 0% – 10%

- \[ \] 11% – 25%

- \[ \] 26% – 50%

- \[ \] More than 50%

- \[ \] Unsure / Unable to estimate

Question A3 asks the respondent to estimate what proportion of their AWS spend is wasted, using bands rather than asking for a free number, since almost nobody knows the exact figure and forcing precision would produce worse data.

**A4. Which categories of cloud waste have you encountered in your environment?**

*(Select ALL that apply)*

- \[ \] Idle compute resources (e.g., underutilized EC2 instances)

- \[ \] Unattached storage volumes (e.g., unattached EBS volumes)

- \[ \] Unused static IP addresses (e.g., unassociated Elastic IPs)

- \[ \] Oversized / Overprovisioned database instances (e.g., RDS)

- \[ \] Forgotten or idle network gateways and load balancers (e.g., NAT Gateways, ELBs)

- \[ \] Untagged or incorrectly tagged resources

- \[ \] None of the above

Question A4 asks which categories of cloud waste the respondent has encountered, as a multiple selection covering idle compute, unattached storage, unused addresses, oversized databases, forgotten gateways and load balancers, and untagged resources.

**A5. "Manual cost review processes are adequate for managing cloud expenditure in my operating environment."**

*(Select ONE option)*

- \[ \] Strongly Disagree

- \[ \] Disagree

- \[ \] Neutral

- \[ \] Agree

- \[ \] Strongly Agree

Question A5 is a Likert item asking how far the respondent agrees that manual cost review is adequate for the environment they work in.

**A6. How comfortable are you with an automated system that permanently deletes an identified waste resource once a designated grace period has passed?**

*(Select ONE option)*

- \[ \] 1 – Extremely Uncomfortable

- \[ \] 2 – Somewhat Uncomfortable

- \[ \] 3 – Neutral

- \[ \] 4 – Somewhat Comfortable

- \[ \] 5 – Extremely Comfortable

Question A6 asks how comfortable the respondent would be with a system that deletes a resource automatically once a grace period has passed, again on a five-point scale. Out of the whole instrument this is the item that most directly shapes the default operating mode the framework ships with, so it is worded carefully and it avoids implying that either answer is the sensible one.

#### 3.2.4.2 Section B1, Cloud Engineers & DevOps Practitioners

**B1.1. Which of the following automated remediation actions would you permit to execute WITHOUT human approval?**

*(Select ALL that apply)*

- \[ \] Stopping idle resources (e.g., stopping an idle EC2 instance)

- \[ \] Applying missing cost or ownership tags automatically

- \[ \] Taking a snapshot and deleting the resource

- \[ \] Releasing unassociated assets (e.g., releasing an unassigned Elastic IP)

- \[ \] None – All actions must require manual human approval

**B1.2. What grace period would you consider acceptable before an unattached EBS volume is permanently deleted?**

(Select ONE option)

- \[ \] Immediate deletion (No grace period)

- \[ \] 1 to 3 days

- \[ \] 7 days

- \[ \] 14 days

- \[ \] 30+ days

**B1.3. In which environment would you be willing to deploy an automated cost governance framework?**

(Select ONE option)

- \[ \] Strictly confined to Development and Staging accounts only

- \[ \] Production accounts (with restricted, non-destructive actions only)

- \[ \] Production accounts (with full automated remediation enabled)

- \[ \] Neither – I would not deploy automated cost governance scripts

B1.4. How would you prefer to receive alerts regarding flagged waste resources and pending remediation actions?

(Select ALL that apply)

- \[ \] Email notifications

- \[ \] Instant messaging (e.g., Slack / Microsoft Teams)

- \[ \] Ticketing systems (e.g., Jira / ServiceNow)

- \[ \] Dedicated web dashboard only

Cloud engineers and DevOps practitioners answer four questions of their own. The first asks which remediation actions they would allow to run without any human approval at all, listing stop, tag, snapshot-and-delete and release separately rather than lumping them into one item. The second asks what grace period they would consider acceptable before an unattached EBS volume gets deleted for good. Third, whether a cost governance framework would go into a production account or stay confined to development and staging, which is a question about trust more than about capability. The last of the four asks how they would prefer to receive the alerts themselves, covering email, Slack, ticketing systems and dashboard only as the options.

#### 3.2.4.3 Section B2, Startups & SMEs

**B2.1. Does your organization currently have anyone formally responsible for monitoring and managing cloud costs?**

*(Select ONE option)*

- \[ \] Yes, a dedicated role (e.g., FinOps Lead, Cloud Cost Manager)

- \[ \] Yes, assigned as an additional responsibility to an existing engineer/manager

- \[ \] No formal responsibility assigned to anyone

**B2.2. What has primarily prevented your organization from adopting cloud cost management tools in the past?**

*(Select ALL that apply)*

- \[ \] Tooling cost / Subscription pricing

- \[ \] High setup complexity or steep learning curve

- \[ \] Lack of engineering time or bandwidth to deploy and maintain

- \[ \] Simple lack of awareness regarding available solutions

- \[ \] Nothing – We currently use cost management tools

**B2.3. What minimum percentage of monthly AWS cost savings would need to be demonstrated for your organization to adopt a cost governance framework?**

*(Select ONE option)*

- \[ \] Less than 5% saving

- \[ \] 5% – 10% saving

- \[ \] 11% – 20% saving

- \[ \] More than 20% saving

**B2.4. Would a single-command AWS CloudFormation stack deployment meaningfully lower the barrier for your team to adopt a cost framework?**

*(Select ONE option)*

- \[ \] Yes, significantly

- \[ \] Yes, somewhat

- \[ \] Neutral / No difference

- \[ \] No, deployment method is not a barrier for us

Startup and SME respondents answer a different four entirely. The first asks whether their organization has anybody at all formally responsible for cloud cost. The second asks what has previously stopped them adopting any cost management tool, offering cost, complexity, time and simple lack of awareness as the options. The third asks how much monthly saving would need to be demonstrated to them before they would deploy something like this framework at all. The fourth asks whether a one-command CloudFormation deployment would meaningfully lower that barrier, which is the whole premise of packaging the thing as a stack in the first place.

#### 3.2.4.4 Section B3, Students & Educators

**B3.1. Does cloud cost management or FinOps currently appear anywhere in your curriculum or coursework?**

*(Select ONE option)*

- \[ \] Yes, as a dedicated module or course

- \[ \] Yes, briefly touched upon within general cloud computing subjects

- \[ \] No, it is not covered in the curriculum

**B3.2. How useful would a fully documented and deployable reference framework be as an academic or teaching resource?**

*(Select ONE option)*

- \[ \] 1 – Not Useful At All

- \[ \] 2 – Slightly Useful

- \[ \] 3 – Moderately Useful

- \[ \] 4 – Very Useful

- \[ \] 5 – Extremely Useful

**B3.3. Which AWS services or concepts would you most like to see demonstrated inside an integrated working governance framework?**

*(Select ALL that apply)*

- \[ \] Serverless orchestration (e.g., AWS Lambda, Step Functions)

- \[ \] Automated metric collection & monitoring (e.g., Amazon CloudWatch, EventBridge)

- \[ \] Resource tagging and infrastructure policies (e.g., AWS Config)

- \[ \] Programmatic billing & cost reporting APIs

- \[ \] Infrastructure as Code deployment (e.g., AWS CloudFormation / CDK)

**B3.4. If given access to a complete, open-source cost governance framework, would you actually deploy it inside a lab or teaching account?**

*(Select ONE option)*

- \[ \] Yes, definitely

- \[ \] Likely yes, for evaluation or demonstration purposes

- \[ \] Unlikely, interested in studying the documentation/architecture only

- \[ \] No

Students and educators answer four questions aimed squarely at the teaching use case. The first asks whether cloud cost management appears anywhere at all in their current curriculum. The second asks how useful a documented and deployable reference framework would be to them as a teaching resource. Third, which AWS services they would most want to see demonstrated inside one integrated working system rather than in isolation. The last one asks whether the framework would get deployed in a lab or a teaching account, since interest and deployment are not the same thing.

#### 3.2.4.4 Section B4, Cloud Architects & Consultants

**B4.1. How frequently does cloud cost optimization or waste reduction come up during your client engagements?**

*(Select ONE option)*

- \[ \] In almost every engagement (80%+ of clients)

- \[ \] Frequently (50%–79% of clients)

- \[ \] Occasionally (20%–49% of clients)

- \[ \] Rarely or Never (Less than 20% of clients)

**B4.2. Which cloud waste conditions do you encounter most frequently inside client accounts?**

*(Select ALL that apply)*

- \[ \] Unattached storage volumes and unassociated Elastic IPs

- \[ \] Underutilized or idle compute resources (EC2/ECS)

- \[ \] Overprovisioned database instances

- \[ \] Orphaned snapshot backups and outdated image storage

- \[ \] Lack of standard tagging, preventing cost allocation

- \[ \] Idle network infrastructure (NAT Gateways / Load Balancers)

**B4.3. When delivering cost governance solutions for clients, how likely are you to extend an existing open-source framework rather than building a custom solution from scratch?**

*(Select ONE option)*

- \[ \] 1 – Highly likely to build custom solutions from scratch

- \[ \] 2 – Prefer building custom solutions

- \[ \] 3 – Neutral / Depends entirely on the client

- \[ \] 4 – Prefer adapting an existing framework

- \[ \] 5 – Highly likely to adapt an existing open-source framework

**B4.4. What would be your primary hesitation or concern regarding recommending an automated remediation system to a client?**

*(Select ONE option)*

- \[ \] Risk of accidental disruption to business-critical or production services

- \[ \] Client reluctance / Security policy against granting automated deletion permissions

- \[ \] Difficulty in auditing automated actions and maintaining compliance logs

- \[ \] Lack of customizability for unique client infrastructure setups

- \[ \] Other *(Please specify)*: \_\_\_\_\_\_\_\_\_\_\_\_\_\_\_\_\_\_\_\_\_\_

Cloud architects and consultants will answer the final four questions. The first is to ask how often each cloud waste comes during their client engagements. The second asks which of the eleven waste conditions from Table 2 they run into most often inside client accounts. The third asks whether they would extend or modify a framework of this kind for a client rather than building one from scratch every time. Then the fourth asks what would stop them recommending an automated remediation system to a client, which is the question most likely to surface an objection nobody on the project has thought of.

### 3.2.5 Instrument Delivery and Piloting

A standard web survey form platform carries the survey out to respondents. Nobody logs in and no account gets created anywhere, which keeps the response burden low and removes any chance of collecting an identifier by accident.

Three respondents drawn from the target groups run the whole instrument before anybody else ever sees it. They will help note down whatever reads badly to them in a timespan, because ten minutes is roughly the point where an unpaid respondent starts abandoning a survey or gets impatient so anything running over that must be cut back. Moreover, any item that confused somebody during the pilot then gets rewritten before distribution opens to anybody.

Reliability then gets checked once all the responses are in, treating the Likert items as one set rather than as a collection of independent questions (Jay Beaman & Carly C. Sponarski, 2016). Ethical approval comes through the university process before any distribution happens at all, and the approved form then goes into Appendix B of this report.

## 3.3 Analysis

### 3.3.1 Respondent Profile and Data Integrity

33 usable responses came back from the distribution described in Section 3.2, qualified with the guideline required minimum of 30 respondents, and every one of those 33 recorded has agreed to the agreement on the consent screen before reaching any question. No partial submission reached the analysis stage at all, because the instrument discards anything abandoned before the final page is submitted.

The branching worked exactly as it was designed to. Every respondent completed all six general questions and exactly four targeted questions belonging to the group they selected at A1, and not one response contains data from a branch the respondent was never routed into. That matters because a leak would have meant somebody answering questions written for a role they do not hold, and those answers would have had to be discarded.

Group distribution came out uneven, and purposive sampling through four separate channels was always going to produce that. Cloud engineers and DevOps practitioners returned ten responses, cloud architects and consultants returned nine, startups and SMEs returned eight, and students and educators returned six. The engineering group coming out largest is quite convenient, since that group is the one most likely to be operating this framework day by day. Six students/educators are on a small base and every finding drawn from that group in Section 3.3.6 is reported with that limitation attached rather than presented as though it were solid.

*Figure 7 shows the distribution of respondents across the four target groups.*

### 3.3.2 General Findings

*Figure 8 shows the current cost review practice across all respondents.*

Question A2 asked how cloud cost currently gets reviewed, and twenty 7 of the 33 works in environments where cost review is manual or absent entirely, split as thirteen on a scheduled manual cycle, nine reviewing ad hoc when a bill looks wrong, and five with no review process of any kind. Only 6 of the 33 reported automated tooling are already in place. The problem this project sets out to address is therefore present in roughly four out of every five environments sampled here, which sits close enough to the industry survey figures reported in Section 2.1.3 to suggest the sample is not unusual.

*Figure 9 shows the estimation of cloud spend wasted in respondents' organization*

Question A3 asked respondents to estimate wasted spending as a band, and twenty 5 of the 33 put that figure above ten percent, which sits right on the 27% to 32% range reported industry wide (Flexera, 2024), with thirteen selecting the eleven to twenty five percent band and ten selecting 26% to 50%. Two respondents estimated that more than half of their AWS spend is wasted outright. Three could not estimate at all, and that inability is itself a finding worth recording, since visibility is the first phase of the FinOps lifecycle and nothing downstream works without it (Fuller & Storment, 2023), because an organization that cannot put a number on its own waste has no way of knowing afterwards whether any intervention actually worked.

*  
*

*Figure 10 shows the waste categories encountered by respondents.*

Question A4 asked which waste categories respondents to have encountered in their own environments. Idle compute and unattached storage volumes tied at 24 selections each, untagged resources followed closely at 23, oversized database instances and forgotten gateways or load balancers both drew 19, and unused Elastic IP addresses drew 17. Four respondents selected none of the above, a figure sitting quite close to the six who reported automated tooling already running.

Those numbers validate the scanner scope already set back in Chapter 1 rather than changing any of it. The four categories chosen for the initial Lambda scanners, being idle EC2, unattached EBS, unassociated Elastic IPs and underused RDS, cover the top ranked condition and three of the remaining five. Untagged resources at 23 selections sits second overall and is already handled through the tag enforcement action, the cheapest remediation in the whole framework and the only one destroying nothing. Missing tags block cost allocation before they cost anything directly (Fuller & Storment, 2023).

*  
*

*Figure 11 shows agreement with the adequacy of manual cost review.*

Question A5 asked whether manual cost review is adequate, and twenty 4 of the 33 disagreed or strongly disagreed, with 14 of those choosing strongly to disagree. 5 sat neutral on the question, 3 agreed and 1 strongly agreed. Practitioners do not think the current approach works, and the strength of that result is more than was expected going in.

Taken together, the five general questions describe an environment where the problem gets recognized very widely and acted upon only rarely, which is the gap the rest of this project exists to close.

### 3.3.3 The Central Finding, Distrust of Automated Deletion

*Figure 12 shows comfortability with automated system that deletes resources*

Question A6 asked how comfortable respondents would be with a system that permanently deletes a waste resource once a grace period has passed. 16 of 33 came back uncomfortable, 10 sat neutral, and only 7 expressed any comfort with the idea at all. Reluctance to hand deletion authority to an automated process is well documented in the governance literature (Guerriero et al., 2019).

Set that against A5 and the result is easily the most important thing in the whole dataset. 24 respondents had already said that manual review does not work where they happen to be. Of those same 24, only 7 were comfortable with automated deletion, 10 came back actively uncomfortable and the remaining 7 would not commit either way.

So, practitioners want the problem solved and they will not trust the obvious solution to it. Designing around that is harder than designing around either straight enthusiasm or straight refusal would be, because it rules out shipping something that only watches and it rules out just as firmly shipping something that acts on its own authority.

Breaking the same question down by group makes the position sharper still. 10 engineers between them produced 8 uncomfortable responses, 2 neutral ones and not a single comfortable one anywhere. Architects and consultants sat far easier with it at 2 uncomfortable against 3 comfortable, while the startup group split 4 against 3. The group least willing to hand over delete authority is the same group that will be running this framework every day, and that is not a comfortable finding for anybody hoping to ship active mode by default.

Dry run therefore ships as the default rather than as an option, so a fresh deployment watches and reports and touches nothing until somebody deliberately changes that. Approval-gate mode exists because ten respondents sat neutral on the question, and neutral is not opposition at all, it is unwillingness to hand a delete permission to something unsupervised. Reversible stop actions still run on their own under the tiered model from Table 2, while permanent deletions wait behind a longer grace period and a snapshot, which matches the shape of the objection rather than arguing with it.

30 comfortable respondents would have justified shipping active mode as the default and treating dry run as just a testing aid. The data came back the other way entirely, so increment three builds dry-run first and active mode last, exactly as Section 3.1.3 already sets out.

### 3.3.4 Cloud Engineers and DevOps Practitioners

*Figure 13 shows permitted automated remediation actions.*

10 respondents have answered this branch and their answers split neatly along the reversibility line from Section 2.1.8 without anybody prompting them to do so.

Stopping an idle resource, applying a missing tag and releasing an unassociated Elastic IP each have drawn 7 selections out of 10 of them. While snapshot and delete just drew 2 of them, and another 2 respondents refused automation entirely and wanted manual approval on absolutely everything.

A 7 against 2 is the whole safety model stated in a single number, and nothing else anywhere in the survey has put the design constraint that plainly. It appears that Engineers will authorize whatever they can undo afterwards and refuse whatever they cannot undo, which is the same split the billing mechanics aimed to produce. Elastic IP release is worth a note of its own here, since releasing an address cannot be undone either and it has still drawn 7 of the 10, so assumption is made that because nobody loses any data over a lost address and getting a new one costs almost nothing.

*Figure 14 shows acceptable grace periods before volume deletion.*

Question B2 asked what grace period is acceptable before an unattached EBS volume is deleted. Three chose 14 days, three chose 7 days, two chose 30 or more, one chose 1 to 3 days, and one accepted immediate deletion with no grace period whatsoever. No single value commands anything close to a majority, so the grace period ships as a configurable parameter carrying a 14 default, that being the longest value with multiple support behind it and comfortably inside the 30-day figure already written into Table 2.

*Figure 15 shows environment where respondents are willing to deploy the framework*

Question B3 asked where the framework is allowed to run matters rather more than the headline number would suggest. 6 of 10 would put it in production, 3 would keep it in development and staging, and 1 would not deploy it anywhere. That production majority arrives with a condition attached to it, being that the actions stay restricted and non-destructive, and a framework offering only one operating mode will fail that condition on the spot.

*Figure 16 shows preferred alert channels*

Question B4 asked about alert delivery, and it has come back as predicted as anyone would expect it to. Email has drawn 7, instant messaging 5, ticketing systems 4, and 1 respondent just wanted a dashboard and nothing else at all. SNS has already covered both email and Slack between them. However, Ticketing at 4 of 10 is quite unexpected, and it was enough to log as an SNS to Jira integration as future work, though that currently stays outside of the current scope.

### 3.3.5 Startups and SMEs

*Figure 17 shows the amount of organization with a proper cloud waste expert*

Eight respondents have answered this branch, and the findings coming out of it are about barriers rather than about features. Question B1 asked who owns cloud cost inside the organization. 4 said that the responsibility is bolted onto an existing engineer or manager, 2 have a dedicated role for it, and 2 have nobody responsible at all. Meaning that 6 of 8 have either nobody or somebody handling it as a side duty, which landed very close to the staffing profile this framework was written for in the first place, and also matched the finding that smaller organizations rarely staff cost governance at all (CNCF, 2023).

*Figure 18 shows barriers to previous tool adoption.*

Question B2 asked what has stopped them adopting cost management tooling in the past, and tooling cost drew 6 of the 8, setup complexity drew 5, lack of engineering time drew 4, and simple unawareness drew 3. One respondent already uses cost tooling and reported facing no barrier at all.

Cost coming out as the top barrier is a direct argument for the architecture already chosen here. Every service in this framework sits inside the AWS Free Tier or costs a few cents monthly, as set out in Section 2.3.3, so the tooling cost objection simply does not apply to it. Complexity at 5 of 8 is much the harder of the 2, and it is the objection that CloudFormation packaging exists to answer directly (Morris, 2021).

*Figure 19 shows the savings needs for adopting the framework*

Question B3 asked what level of saving would justify adoption, and 5 want 11% to 20% and 3 want more than 20%, meaning every single respondent in this group needs double digit savings demonstrated to them before they will deploy anything at all. That sets a hard bar for the evaluation phase in increment five, since a framework recovering eight percent would not satisfy 1 respondent out of the 8.

*Figure 20 shows the perceived impact of CloudFormation deployment on adoption.*

Question B4 asked whether a single command CloudFormation deployment lowers that barrier at all. 3 said significantly, 3 said somewhat, 1 was neutral and 1 said deployment method is not a barrier for them anyway. 6 of 8 positive is a clear enough result to keep the IaC packaging as a headline feature of the framework rather than as an implementation detail buried in the appendix.

### 3.3.6 Students and Educators

*Figure 21 shoes the portion of student or educator with FinOps coursework*

Only 6 respondents have answered this branch, so every finding above has carried that very small base as a standing caveat. Question B1 asked about curriculum coverage, and 4 reported cloud cost management appearing as a dedicated module or a course, 1 said it gets briefly touched on inside general cloud subjects, and 1 said it is absent altogether. The coverage is a lot better than expectation here, even though 4 out of 6 drawn from a base of only 6 is not a ideal number that can carry an argument on its own.

*Figure 22 shows usefulness of the framework as academic resources*

Question B2 asked how useful a documented and deployable reference framework would be for them. Four rated it 4 out of 5, one rated it 5, and one rated it 2. Five of six therefore placed it at four or more, and that is about as positive as a six-person base can get.

*Figure 23 shows concepts to demonstrate in a governance framework*

Question B3 asked which services they would most want to see demonstrated, and Infrastructure as Code deployment drew 3 of the 6, automated metric collection drew 2, and serverless orchestration drew 1. IaC leading here lines up neatly with the SME finding on CloudFormation, and both groups arrive at the same conclusion from completely opposite directions, one wanting it for reproducibility in teaching and the other wanting it purely for ease of adoption.

*Figure 24 shows perceived usefulness as a teaching resource*

Question B4 asked whether they would go and deploy it themselves. 3 said definitely, 2 said likely for evaluation or demonstration purposes, and 1 would only ever study the documentation. Interest and actual deployment are not the same thing at all, and 5 of 6 willing to deploy in some form is a reasonable result from a group where account access is often limited.

### 3.3.7 Cloud Architects and Consultants

*Figure 25 shows waste conditions most frequently encountered in client accounts*

9 respondents answered this branch, and this group produced the sharpest objections anywhere in the survey. Question B1 asked how often cloud waste comes up during client work, and 3 see it in over 80% of engagements, 3 see it in 50% to 79%, 2 see it occasionally and 1 rarely or never. 6 of the 9 therefore encounter it in most of the client work they are doing.

*Figure 26 shows waste condition encountered the most*

Question B2 asked which conditions appear most often inside client accounts. Unattached storage volumes and unassociated Elastic IPs together drew 8 of 9, the highest single figure in any branch of the survey. Idle computes drew 6, missing tagging preventing cost allocation also drew 6, oversized databases drew 4, and orphaned snapshots and idle network infrastructure drew 3 each.

Storage and address waste topping this list is a useful correction to an assumption that was carried all the way through Chapter 2. Idle computes get most of the attention in the FinOps literature simply because the hourly rates attached to it are larger (Fuller & Storment, 2023), yet the practitioners who see the client accounts report the orphaned storage and address problems more often than anything else. Both of those conditions are non-stoppable and must be deleted or released, according to Section 2.1.8, so the highest frequency waste in real client estates is also the waste that carries the most remediation risk.

That single figure of 8 out of 9 is enough on its own to reorder the scanner build priority for increment two.

*Figure 27 shows likelihood of open-source framework being used.*

Question B3 asked how likely they are to extend an existing framework rather than build custom. 2 rated themselves highly likely to adapt, 3 preferred adapting, 2 were neutral and entirely dependent on the client, 1 preferred building customs and one was highly likely to build from scratch. 5 of 9 lean toward adaptation, supporting the reference framework positioning taken back in Chapter 1 (CNCF, 2024), though the 4 leaning the other way are a reminder that the modular design has to survive being pulled apart for parts.

*Figure 28 shows primary hesitations regarding automated remediation*

Question B4 asked what the primary hesitation would be about recommending automated remediation to a client. 4 named the risk of accidental disruption to business-critical services, 2 named client security policy standing against granting deletion permissions, 2 named difficulty auditing automated actions afterwards, and 1 named a lack of customizability.

The auditing objection is the one that this framework currently answers least well of the four. Disruption risk is addressed through grace periods and the approval gate, security policy is addressed through least privilege IAM and dry-run mode, and customizability is addressed through the modular design. Audit logging exists only as CloudWatch execution logs at present, and that is not the same thing as a compliance grade audit trail covering every remediation decision taken. Increment four will therefore write remediation records into S3 in a form that can be produced later as evidence, and that requirement came directly out of this question rather than out of the original design.

### 3.3.8 Final List of User Requirements

Every requirement below is traced back to a specific question in the instrument rather than to developer preference. Table 6 sets out the full list with the supporting evidence attached to each one of them.

**Table 6 Final list of user requirements derived from the survey analysis**

| **ID** | **Requirement**                                                                                          | **Evidence**                                                                                            | **Priority**  |
|--------|----------------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------|---------------|
| R1     | Dry-run mode ships as the deployment default, taking no destructive action until explicitly reconfigured | A6, 16 of 33 uncomfortable with automated deletion, 0 of 10 engineers comfortable                       | Mandatory     |
| R2     | Approval-gate mode available as an operating mode between dry-run and active                             | A6, 10 of 33 neutral rather than opposed                                                                | Mandatory     |
| R3     | Reversible actions (stop, tag) run automatically, permanent actions (delete, release) do not             | Engineer B1, 7 of 10 permit stop and tag against 2 of 10 permitting snapshot-and-delete                 | Mandatory     |
| R4     | Snapshot taken automatically before any volume deletion                                                  | Engineer B1, snapshot-and-delete lowest permitted action; Architect B4, disruption risk cited by 4 of 9 | Mandatory     |
| R5     | Grace period configurable per resource type, defaulting to 14 days                                       | Engineer B2, no majority value, responses spread from immediate to 30+ days                             | Mandatory     |
| R6     | Restricted non-destructive operating profile suitable for production accounts                            | Engineer B3, 6 of 10 accept production only under restriction                                           | High          |
| R7     | Scanner coverage for idle compute, unattached storage, unassociated addresses and oversized databases    | A4, top four categories at 24, 24, 19 and 17 selections                                                 | Mandatory     |
| R8     | Tag enforcement as a non-destructive immediate action                                                    | A4, untagged resources 23 of 33; Architect B2, tagging gap 6 of 9                                       | High          |
| R9     | Structured remediation audit trail written to S3, separated from CloudWatch execution logs               | Architect B4, auditing difficulty cited by 2 of 9; no existing provision                                | High (new)    |
| R10    | Single-command CloudFormation deployment with no post-deployment manual configuration                    | SME B4, 6 of 8 positive; SME B2, complexity barrier 5 of 8; Student B3, IaC top choice 3 of 6           | Mandatory     |
| R11    | Alert delivery via email and instant messaging, with ticketing integration as future work                | Engineer B4, email 7 of 10, messaging 5 of 10, ticketing 4 of 10                                        | High / Future |
| R12    | Zero or near-zero running cost using Free Tier services only                                             | SME B2, tooling cost top barrier at 6 of 8                                                              | Mandatory     |
| R13    | Quantified savings reporting capable of demonstrating double-digit percentage recovery                   | SME B3, all 8 require 11% or greater demonstrated saving                                                | High          |
| R14    | Modular component design permitting individual parts to be replaced or extended                          | Architect B3, 4 of 9 lean toward custom builds; B4 customizability cited                                | Medium        |

The requirements divide quite unevenly across the different parts of the framework. Four of them concern the safety model, which reflects where the objections concentrated, and only two concern detection scope, because the scanner categories chosen in Chapter 1 were already validated rather than challenged by question A4. Nothing anywhere in the survey requires a change to the three-layer architecture itself. Two requirements are new, which are the audit trail in R9 and the ticketing integration noted as future work in R11, and both came out of questions asked to the two most experienced groups.

# Chapter 4: Conclusion

## 4.0 Chapter Overview

Chapter 4 closes out the Investigation Report. Section 4.1 sets out what the Investigation Report achieved and whether the research behind it went deep enough to support the building that follows. Section 4.2 covers the gaps that remain in the research and the design, both the ones already known and the ones that only became visible once the survey data came back. Section 4.3 closes with a short statement of readiness for the build.

## 4.1 Achievement of the Investigation

### 4.1.1 What the Investigation Set Out to Establish

Three things had to be settled before any code could be written for this project. Whether the problem is real and large enough to justify a final year project at all. Whether anything already sitting on the market solves it, in which case building yet another one would be wasted effort. And whether the architecture drawn up back in Chapter 1 stands up to what practitioners want from a system of this kind.

All three of them were settled, and the order they came in matters, because a negative answer on any one of them would have stopped this project outright rather than just reshaped it.

### 4.1.2 The Problem Is Real

Chapter 2 established cloud waste as a documented and persistent condition rather than an assumed one. Industry survey data puts wasted spending somewhere between 27% and 32% percent, and that figure has barely moved across successive annual reports since 2019. Academic measurement of public IaaS environments found sustained under-utilization to be a normal feature of unmanaged accounts rather than just an occasional fault.

The survey run in Chapter 3 then confirmed the same thing inside the sampled population. 27 of the 33 respondents work with manual cost review or with none, and 25 of the 33 estimate that more than a tenth of their AWS spend is going to waste. Independent literature and primary data both arrive at the same place, and that is a considerably stronger position than either one would give on its own.

### 4.1.3 Existing Solutions Leave a Gap

Three systems were examined in Section 2.2 and every one of them is good at whatever it was built for. CloudHealth reports and allocates costs with real depth behind it and then leaves the actual fix to a human being. Cloud Custodian detects and remediates properly inside the account; however, it carries no machine learning anomaly detection, no cost reporting and no built-in safety model whatsoever. AWS Instance Scheduler demonstrates the serverless CloudFormation pattern this project also uses, and it performs no detection at all.

Nothing reviewed anywhere combines in-account serverless execution, dual detection, a remediation safety model that separates reversible actions from permanent ones, single stack deployment and savings reporting. That gap is specific enough to build against, and it is narrow enough to be defensible in front of a panel.

### 4.1.4 The Architecture Survived Contact with Practitioners

The strongest result of the whole investigation is that the survey changed nothing structural at all. 33 practitioners spread across four user groups answered ten questions each of them, and not one single response requires a change to the three-layer architecture, to the scanner categories, or to the phased build plan.

Question A4 confirmed that the four scanner categories chosen back in Chapter 1 cover the top ranked waste condition and three of the remaining five. Engineer question B1 confirmed the reversibility split that Section 2.1.8 derived out of the AWS billing mechanics, with 7 of 10 permitting reversible actions against only 2 of 10 permitting the permanent ones. SME question B2 confirmed tooling cost as the top adoption barrier, and the Free Tier architecture answers that one directly.

The A5 and A6 pairing did rather more than just confirm. 24 respondents said manual review does not work and only 7 were comfortable with automated deletion, while the 10 engineers between them produced 8 uncomfortable responses with not one comfortable at all. Dry-run default, approval gating and the tiered safety model were all designed well before that data existed, and the data then landed exactly where those decisions had assumed it would.

### 4.1.5 Sufficiency of Research

Judging against what the building needs from it, the investigation is deep enough in three areas and honest about a fourth.

Section 2.1.8 has considerably done more work than every other section in the same Chapter 2. Which is when AWS resources carry a stop or delete verb, it is not something that the FinOps literature sets out, and every safety decision in this framework highly depends on that one distinction. 11 waste conditions have come out from it with their billing trigger, remediation call, reversibility and safeguard attached to each, and Table 2 now reads as a build specification rather than as background.

Technology selection in the same chapter went the same way as that. CloudFormation over Terraform, DynamoDB over a relational store, and Cost Anomaly Detection over a model trained from scratch. Each choice in Section 2.3 argues against the alternative that was considered rather than surveying whatever AWS happens to offer, and every one of those reasons traces back to a constraint set earlier in the report.

Fourteen numbered requirements came out of Section 3.3.8, and every single one of them traces back to a specific survey question rather than to preference. That traceability is what will make them defensible during the evaluation, because each requirement can be tested against whatever evidence produced it in the first place.

Against all of that, the sampling is where this investigation comes out weakest and it should be said plainly. Six students and educators responded, which is a base too small to carry any argument on its own, and every finding drawn from that group is reported with the caveat attached. No interviews ran alongside the survey either, or that is the other half of the weakness. That was a deliberate scoping decision explained in Section 3.2.1, and it still leaves this single method study.

## 4.2 Gaps in Research and Design

### 4.2.1 Two Technical Gaps Not Previously Identified

Writing this report surfaced two design problems that neither the literature nor the survey would ever have caught between them, and both need fixing before increment two rather than after it.

First being AWS Cost Anomaly Detection, it has a cold start problem in it. The way CAD works is it trains itself on historical cost and usage data and returns useful data until roughly ten days of billing history in the account. A Free Tier account opened in week one of the projects will have no such history in it whatsoever. So according to current plan, assuming to enable CAD in increment two, half of the machine learning dual detection design will stay silent through most of the building and even quite possibly into the evaluation window as well. So, to fix it, moving the monitor into increment one alongside the IAM and Config can make the whole thing work, since history then can accumulate quietly while the scanner functions are still being written.

Region binding is much the more serious problem of the two. Every boto3 client inside a scanner binds itself to one region, and anything sitting in a region the scanner never queries stays invisible to it no matter how idle it happens to be. Forgotten regions accumulate waste precisely because nobody ever goes looking inside them. As it is currently designed, this framework will report a clean account while an abandoned NAT Gateway bills away in eu-west-1 and nobody ever hears about it. Nothing in Chapter 1 or Chapter 2 addressed that, and iterating the scanners across regions is a required addition rather than an enhancement anybody can defer.

### 4.2.2 Enhancements the Survey Made Visible

Two requirements emerged out of the survey that the original design did not contain, and each is an addition to the framework rather than a correction of it.

Requirement R9 covers a structured audit trail. 2 of the 9 architects named difficulty auditing automated actions afterwards as their primary hesitation about recommending an automated remediation system to any client. The framework already writes CloudWatch execution logs, and those records that a Lambda function ran at a given time, which is not at all the same artefact as a durable record of every remediation decision with its justification attached to it. Writing remediation records into S3 in a form that can be produced later as evidence is a modest addition to increment four, and it answers an objection raised by the most commercially experienced group in the whole sample.

Requirement R11 covers ticketing integration. Four of the ten engineers preferred receiving their alerts through Jira or ServiceNow rather than through email or Slack. SNS already supports the fan out pattern that this would need, so the addition itself is small, though it sits outside the current scope and is recorded as future work rather than being pulled into the build.

Both demonstrate the data gathering doing exactly the job it was there to do. The survey was run to test whether the overall direction was right, and it returned a clear yes to the architecture while also surfacing two capabilities worth having that nobody had thought to include in the first place.

### 4.2.3 Known Limitations Carried Forward

Four limitations were accepted during scoping and all four remain in place. Instance-store backed EC2 instances are excluded from automated remediation entirely, for the reason set out in Section 2.1.8, meaning that no stop operation exists for them and terminating one destroys the storage attached to it. Those instances raise an alert, and nothing further happens. Coverage is therefore incomplete by design here, and a future version could handle them through a snapshot to AMI workflow taken before any termination runs.

Amazon QuickSight offers only a 30-day trial on Standard Edition, and the evaluation phase may well outrun that window. Section 2.3.3 records a Chart.js substitute reading from the same S3 archive as the contingency for this, and that preserves the reporting capability at the cost of some of the polish.

The Cost Explorer API charges per request, and while caching and query batching together keep that manageable, a scan cadence set too aggressively would turn the monitoring framework into a small cost center of its own. The scan interval therefore needs bounding as a configuration constraint rather than being left fully open to whoever deploys it.

The literature and the practitioners disagreed on one point and the disagreement is unresolved. FinOps writing treats idle compute as the headline waste category because the hourly rates attached to it are larger, while the nine architects who see the most client accounts put unattached storage and unassociated addresses first at eight of nine, which is above idle compute at six. Both positions may well be true at once, since computes waste more money per individual instance while storage and addresses are far more numerous and much more easily forgotten about. Increment five should measure which produces the larger recovered figure in practice rather than assuming either source is correct.

## 4.3 Concluding Remarks

The first part of this project sets out to establish whether an automated serverless FinOps framework is worth building at all and whether the design drawn up for it holds. Both of those questions came back answered.

Cloud waste is documented in the literature, confirmed in the sampled population and unresolved by the tools currently available. The architecture designed against that problem is now tested against 33 practitioners and it came back structurally unchanged, with the safety model in particular matching the shape of the objections those practitioners raised. Fourteen requirements now exist with evidence attached to each of them, and Table 2 is a build specification precise enough to write code against.

Two technical gaps were found during the writing of this report, and both carry straightforward fixes that are folded into the existing plan. Two enhancements came out of the survey, and both are additions worth making. None of the four disturb the phased structure already set out in Section 3.1.3.

What remains now is the building itself. Increment one begins with the AWS environment, the IAM policies and the Cost Anomaly Detection monitor, and the work proceeds from there.

# References

Ahmad et al. (2017). *Unsupervised real-time anomaly detection for streaming data*. Retrieved from ScienceDirect: https://www.sciencedirect.com/science/article/pii/S0925231217309864?via%3Dihub

Amazon. (2025). *Organizing Your AWS Environment Using Multiple Accounts*. Retrieved from AWS: https://docs.aws.amazon.com/whitepapers/latest/organizing-your-aws-environment/organizing-your-aws-environment.html

Amazon. (2026). *AWS*. Retrieved from AWS: https://aws.amazon.com/cn/about-aws/global-infrastructure/

Amazon. (2026). *AWS Cost Anomaly Detection*. Retrieved from AWS: https://aws.amazon.com/cn/aws-cost-management/aws-cost-anomaly-detection/

Armbrust et al.. (2010). *A view of cloud computing*. Retrieved from ACMDL: https://dl.acm.org/doi/10.1145/1721654.1721672

Atlassian. (2026). *Waterfall Methodology: A Comprehensive Guide*. Retrieved from Atlassian: https://www.atlassian.com/agile/project-management/waterfall-methodology

AWS. (2026). *Detecting unusual spend with AWS Cost Anomaly Detection*. Retrieved from AWS: https://docs.aws.amazon.com/cost-management/latest/userguide/manage-ad.html

AWS. (2026). *Instance Scheduler on AWS*. Retrieved from AWS: https://docs.aws.amazon.com/solutions/instance-scheduler-on-aws/

AWS. (2026). *Stopping an Amazon RDS DB instance temporarily*. Retrieved from AWS: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_StopInstance.html

AWS. (2026). *What is CloudFormation?* Retrieved from AWS: https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/Welcome.html

Baldini et al. (2017). *Serverless Computing: Current Trends and Open Problems*. Retrieved from Springer Nature Link: https://link.springer.com/chapter/10.1007/978-981-10-5026-8_1

Beck et al. (2001). *Manifesto for Agile Software Development*. Retrieved from agilemanifesto: https://agilemanifesto.org/

Boehm, B. W. (1988). *A spiral model of software development and enhancement*. Retrieved from IEEE Xplore: https://ieeexplore.ieee.org/document/59

Bowen, G. A. (2009). *Qualitative Research Journal*. Retrieved from emerald Insight: https://www.emerald.com/qrj/article-abstract/9/2/27/360733/Document-Analysis-as-a-Qualitative-Research-Method?redirectedFrom=fulltext

Chandola et al. (2009). *Anomaly detection: A survey*. Retrieved from ACMDL: https://dl.acm.org/doi/10.1145/1541880.1541882

CNCF. (2023). *Cloud Native and Kubernetes Finops Microsurvey*. Retrieved from CNCF: https://www.cncf.io/reports/cloud-native-and-kubernetes-finops-microsurvey/

CNCF. (2024). *The Path to a Well Managed Cloud*. Retrieved from Cloud Custodian: https://cloudcustodian.io/

Davis, F. D. (1989). *Perceived Usefulness, Perceived Ease of Use, and User Acceptance of Information Technology* . Retrieved from MISQ: https://misq.umn.edu/misq/article-abstract/13/3/319/191/Perceived-Usefulness-Perceived-Ease-of-Use-and?redirectedFrom=fulltext

Etikan, Musa & Alkassim. (2015). *Comparison of Convenience Sampling and Purposive Sampling*. Retrieved from ScienceePC: https://doi.org/10.11648/j.ajtas.20160501.11

Eyk et al. (2018). *A SPEC RG Cloud Group's Vision on the Performance Challenges of FaaS Cloud Architectures*. Retrieved from ACMDL: https://dl.acm.org/doi/10.1145/3185768.3186308

FinOpFoundation. (2026, March). *What is FinOps?* Retrieved from FinOps Foundation: https://www.finops.org/introduction/what-is-finops/

FinOpsFoundation. (2026). *FinOps Framework*. Retrieved from FinOps Foundation: https://www.finops.org/framework/capabilities/finops-practice-operations/

Fuller & Storment. (2023). *Cloud FinOps by J.R. Storment, Mike Fuller ISBN 978109813532 Digital Download*. Retrieved from Ebook: https://www.scribd.com/document/1002794440/Ebook-Cloud-FinOps-by-J-R-Storment-Mike-Fuller-ISBN-978109813532-digital-download

Gartner. (2023, April 19). *Gartner Forecasts Worldwide Public Cloud End-User Spending to Reach Nearly \$600 Billion in 2023*. Retrieved from Gartner: https://www.gartner.com/en/newsroom/press-releases/2023-04-19-gartner-forecasts-worldwide-public-cloud-end-user-spending-to-reach-nearly-600-billion-in-2023

Gill et al. (2022). *AI for Next Generation Computing: Emerging Trends and Future Directions*. Retrieved from arXiv: https://arxiv.org/abs/2203.04159

Guerriero et al. (2019). *Adoption, Support, and Challenges of Infrastructure-as-Code: Insights from Industry*. Retrieved from IEEE Xplore: https://ieeexplore.ieee.org/document/8919181

IEA. (2026). *Key Questions on Energy and AI*. Retrieved from iea: https://www.iea.org/reports/key-questions-on-energy-and-ai

Jay Beaman & Carly C. Sponarski. (2016). *Rethinking Internal Consistency in Cronbach's Alpha*. Retrieved from Taylor & Francis: https://www.tandfonline.com/doi/full/10.1080/01490400.2015.1127189

Jonas et al. (2019). *Cloud Programming Simplified: A Berkeley View on Serverless Computing*. Retrieved from UC Berkeley: https://www2.eecs.berkeley.edu/Pubs/TechRpts/2019/EECS-2019-3.html

Krosnick, J. A. (2017). *Questionnaire Design*. Retrieved from Springer Nature Link: https://link.springer.com/chapter/10.1007/978-3-319-54395-6_53

Larman & Basili. (2003). *Iterative and incremental developments. a brief history*. Retrieved from IEEE Xplore: https://ieeexplore.ieee.org/document/1204375

Leitner & Cito. (2016). *Patterns in the Chaos—A Study of Performance Variation and Predictability in Public IaaS Clouds*. Retrieved from ACMDL: https://dl.acm.org/doi/10.1145/2885497

Luxner, T. (2023, April 5). *Cloud computing trends and statistics: Flexera 2023 State of the Cloud Report*. Retrieved from flexera: https://www.flexera.com/blog/finops/cloud-computing-trends-flexera-2023-state-of-the-cloud-report/

Michelson, B. (2006). *Event-Driven Architecture Overview*. Retrieved from customer.com: https://www.customers.com/articles/event-driven-architecture-overview/

Morris, K. (2021). *Infrastructure as Code*. Retrieved from Ebook: https://dl.ebooksworld.ir/books/Infrastructure.as.Code.2nd.Edition.Kief.Morris.OReilly.9781098114671.EBooksWorld.ir.pdf

Nulty, D. D. (2008). *The adequacy of response rates to online and paper surveys: what can be done?* Retrieved from Taylor & Francis: https://www.tandfonline.com/doi/abs/10.1080/02602930701293231

Patros et al. (2024). *Toward Sustainable Serverless Computing*. Retrieved from IEEE Xplore: https://ieeexplore.ieee.org/document/9646540

Paul, F. (2023). *HashiCorp State of Cloud Strategy Survey 2023: Inside the maturity model*. Retrieved from HashiCorp: https://www.hashicorp.com/en/blog/hashicorp-state-of-cloud-strategy-survey-2023-inside-the-maturity-model

Peter Mell, Timothy Grance. (2011). *The NIST Definition of Cloud*. Retrieved from NIST: https://doi.org/10.6028/NIST.SP.800-145

Philipp Leitner, Juergen Cito. (2016). *Patterns in the Chaos - a Study of Performance Variation and Predictability in Public IaaS Clouds*. Retrieved from arXiv: https://arxiv.org/abs/1411.2429

Potdar et al. (2020). *Performance Evaluation of Docker Container and Virtual Machine*. Retrieved from ResearchGate: https://www.researchgate.net/publication/341907958_Performance_Evaluation_of_Docker_Container_and_Virtual_Machine

Rahman et al. (2018). *A systematic mapping study of infrastructure as code research*. Retrieved from sciencedirect: https://www.sciencedirect.com/science/article/abs/pii/S0950584918302507?via%3Dihub

Reiss et al. (2012). *Heterogeneity and dynamicity of clouds at scale: Google trace analysis*. Retrieved from ACMDL: https://dl.acm.org/doi/10.1145/2391229.2391236

RENO. (2025). *Cloud Market Share Trends - Big Three Together Hold 63% while Oracle and the Neoclouds Inch Higher*. Retrieved from srgresearch: https://www.srgresearch.com/articles/cloud-market-share-trends-big-three-together-hold-63-while-oracle-and-the-neoclouds-inch-higher

VMWare. (2026). *CloudHealth*. Retrieved from BROADCOM: https://www.broadcom.com/products/software/finops/cloudhealth

Wittig & Wittig. (2023). *Amazon Web Services in Action, Third Edition: An in-depth guide to AWS*. Retrieved from IEEE Xplpore: https://ieeexplore.ieee.org/document/10280661

#  Appendices

## Appendix A: Title Registration Proposal

*Figure 29 Title Registration Proposal page 1*

*Figure 30 Title Registration Proposal page 2*

## Appendix B: Ethics Forms - Fast Track

*Figure 31 Ethics Form Participant Confidentiality*

*Figure 32 Ethics Form Nature of Research page 1*

*Figure 33 Ethics Form Nature of Research page 2*

*Figure 34 Ethics Form Target Participants*

*Figure 35 Ethics Form Support Information page 1*

*Figure 36 Ethics Form Support Information page 2*

## Appendix C: Log Sheets

**Meeting 1**

**Meeting 2**

**Meeting 3**

## Appendix D: Investigation Report Gantt Chart

*Figure 37 Investigation Report Progress Gantt Chart*

## Appendix E: Respondence Demographic Profile

**Table 7 Demographic of Conducted Survey**

| Participant | Amount (per pax) |
| --- | --- |
| Cloud Engineer or DevOps Practitioners | 10 |
| Startups or SMEs on AWS | 8 |
| Students or Educators | 6 |
| Cloud Architect or Consultants | 9 |

*Figure 38 Survey Demographic Pie Chart*
