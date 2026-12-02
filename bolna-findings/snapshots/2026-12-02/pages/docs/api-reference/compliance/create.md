> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Create compliance application API

> Submit a phone number compliance application for India (DLT) with your business details, CIN certificate and GST certificate.

Send the request as `multipart/form-data`. All fields are required, and both `cin_file` and `gst_file` must be PDFs of at most 10 MB. See the [compliance requirements](https://www.bolna.ai/docs/compliance-application/introduction) for details on each document.

Review usually takes 12–24 hours. Track the application with the [list](https://www.bolna.ai/docs/api-reference/compliance/list.md) or [get](https://www.bolna.ai/docs/api-reference/compliance/get.md) API: its `status` moves from `submitted` to `accepted` or `rejected`. Once it is `accepted`, you can [buy phone numbers](https://www.bolna.ai/docs/api-reference/phone-numbers/buy.md).


## OpenAPI

````yaml POST /compliance/create
openapi: 3.1.0
info:
  title: Bolna API
  description: >-
    Use and leverage Bolna Voice AI using APIs through HTTP requests from any
    language in your applications and workflows.
  license:
    name: MIT
  version: 1.0.0
servers:
  - url: https://api.bolna.ai
    description: Production server
security:
  - bearerAuth: []
tags:
  - name: SIP trunks
    description: >-
      Bring-your-own-carrier SIP trunks, their gateways, carrier IPs and
      numbers.
paths:
  /compliance/create:
    post:
      description: >-
        Submit a new phone number compliance application for India (DLT) with
        your business details, CIN certificate and GST certificate. The
        application is reviewed and its `status` moves from `submitted` to
        `accepted` or `rejected`, usually within 24 hours.
      requestBody:
        required: true
        content:
          multipart/form-data:
            schema:
              type: object
              properties:
                first_name:
                  type: string
                  description: Legal first name of the applicant.
                  example: Jane
                last_name:
                  type: string
                  description: Legal last name of the applicant.
                  example: Doe
                company_name:
                  type: string
                  maxLength: 50
                  description: Registered business name. Maximum 50 characters.
                  example: Acme Technologies Pvt Ltd
                gst_number:
                  type: string
                  description: >-
                    GST registration number. It must exactly match the number on
                    the uploaded GST certificate.
                  example: 29ABCDE1234F1Z5
                cin_file:
                  type: string
                  format: binary
                  description: >-
                    CIN (Corporate Identification Number) certificate. PDF only,
                    maximum 10 MB.
                gst_file:
                  type: string
                  format: binary
                  description: GST registration certificate. PDF only, maximum 10 MB.
              required:
                - first_name
                - last_name
                - company_name
                - gst_number
                - cin_file
                - gst_file
      responses:
        '200':
          description: Compliance application submitted for review
          content:
            application/json:
              example:
                message: submitted
        '400':
          description: >-
            Bad request — a field is missing, `company_name` is longer than 50
            characters, a file is not a PDF or is larger than 10 MB, or an
            application with the same details already exists.
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
              examples:
                Missing fields:
                  summary: One or more required fields are missing
                  value:
                    message: all fields are mandatory.
                Company name too long:
                  summary: '`company_name` is longer than 50 characters'
                  value:
                    message: Business name should have 50 characters maximum.
                Invalid file type:
                  summary: The CIN or GST file is not a PDF
                  value:
                    message: CIN file must be a PDF.
                File too large:
                  summary: The CIN or GST file is larger than 10 MB
                  value:
                    message: >-
                      GST file size (12.4MB) exceeds maximum allowed size of
                      10MB.
                Already exists:
                  summary: An application with the same details already exists
                  value:
                    message: >-
                      Application already exists. Please delete the previous
                      application and submit again.
        '404':
          description: The application could not be processed
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
              example:
                message: Unable to process your application. Please contact support.
components:
  schemas:
    Error:
      required:
        - error
        - message
      type: object
      properties:
        error:
          type: integer
          format: int32
        message:
          type: string
  securitySchemes:
    bearerAuth:
      type: http
      scheme: bearer

````

This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.