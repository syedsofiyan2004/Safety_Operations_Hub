# Final acceptance workflow — synthetic pilot

```mermaid
flowchart TD
  A["Company first receives report<br/>Email · Call · CRM · Social · Sales<br/>DE · FR · IT · EN · ES"] --> B["Import source + original receipt evidence"]
  B --> C{"Envelope and row valid?"}
  C -->|No| Q["Quarantine · raw evidence retained"]
  Q --> QR["Processor signed recovery or disposition"]
  QR -->|Recovered record| D
  C -->|Yes| D["Local multilingual extraction<br/>Conservative screening · every item reviewable"]
  D --> E["Processor checks four criteria and source quotes"]
  E --> F{"Human disposition"}
  F -->|Missing evidence| G["Request information / incomplete case"]
  G -->|Later criteria| E
  F -->|No safety signal| X["Signed exclusion with reason"]
  F -->|Potential duplicate| H["Explainable candidate · human confirm/reject"]
  H -->|Confirmed| J["Link sources without automatic merge"]
  H -->|Rejected| I["Create separate case"]
  F -->|Potential case| I
  I --> K["Day zero: first company receipt holding all four criteria"]
  J --> K
  K --> L{"Receipt resolved?"}
  L -->|No| U["Unknown-date alert · export blocked"]
  U -->|Verified correction| K
  L -->|Yes| M["Processor verifies current revision and signs"]
  M --> N["Medical reviewer assesses seriousness, expectedness and causality"]
  N --> O{"Serious unexpected pilot rule applies?"}
  O -->|Yes| P["15 calendar days · Zurich due time"]
  O -->|No| W["No expedited pilot deadline"]
  P --> R["Risk queue · proactive alerts · escalation"]
  R --> S["Generate reviewed demonstrator XML"]
  W --> S
  S --> T["Supervisor reviews and signs exact export release"]
  T --> V["SafetyOne import simulator"]
  V -->|Rejected or error| Y["Outstanding clock · alert · correct/retry"]
  Y --> V
  V -->|ACK and verified hash| Z["Complete only covered clocks · retain ACK"]
  I --> FU["Later follow-up source"]
  FU --> FM["Medical reviewer significance decision"]
  FM -->|Changes seriousness| FC["Independent clock from follow-up receipt"]
  FC --> M
  B -.-> A1["Audit trail · source IDs · versions · signatures"]
  E -.-> A1
  M -.-> A1
  T -.-> A1
  Z -.-> A1
  A1 --> AA["Auditor inspection pack · hash-chain verification"]
```

The workflow demonstrates the approved local synthetic pilot scope. The actual SafetyOne interface,
E2B(R3) mapping and regulatory submission remain client validation work. The acceptance run uses the
demonstrator XML contract and records simulated ACKs.
