# VideoDigestAgent

This directory is the Python code package deployed to Amazon Bedrock AgentCore Runtime.
It receives a bounded set of candidates from the scout Lambda, uses a Strands agent with
Amazon Nova Micro to make structured relevance decisions, and delivers a deterministic
Amazon SES digest.

The application never accepts an email recipient from its invocation payload. Private
configuration is loaded at runtime from the single SSM parameter named by
`PRIVATE_CONFIG_PARAMETER`.
