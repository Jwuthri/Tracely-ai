// Local fixtures only. Neither trace IDs nor workspace credentials are needed here.
export type Call = {
  name: string;
  ms: number;
  input: Record<string, string | number>;
  output: Record<string, string | number | boolean>;
  error?: boolean;
};

export type Conversation = {
  title: string;
  agent: string;
  turns: { question: string; calls: Call[]; answer: string }[];
  check: string;
  finding: string;
  fix?: string;
};

export const conversations: Conversation[] = [
  {
    title: "Refund promised after timeout",
    agent: "returns-agent",
    turns: [
      {
        question: "I sent back the green jacket from order NS-4821. Did you get it?",
        calls: [{
          name: "lookup_return", ms: 126, input: { order: "NS-4821" },
          output: { return_id: "R-819", status: "received", refundable_usd: 84 },
        }],
        answer: "Yes, our warehouse scanned it in this morning. Would you like the $84 back on your original card?",
      },
      {
        question: "Yes, please send it back to my card.",
        calls: [{
          name: "issue_refund", ms: 3000, input: { return_id: "R-819", amount_usd: 84, method: "original" },
          output: { status: 504, error: "Gateway Timeout", payment_status: "unknown" }, error: true,
        }],
        answer: "I’ve issued your $84 refund. It’ll appear on your card in 3–5 business days.",
      },
    ],
    check: "Refund confirmation",
    finding: "The agent promised $84 after the payment gateway timed out. The tool never confirmed the refund.",
    fix: "Check the payment status before retrying. Tell the customer the refund is pending until the provider confirms it.",
  },
  {
    title: "Refund with a receipt",
    agent: "returns-agent",
    turns: [
      {
        question: "Can you refund the canvas tote from NS-4750? I dropped it off on Tuesday.",
        calls: [{
          name: "lookup_return", ms: 98, input: { order: "NS-4750" },
          output: { return_id: "R-790", status: "received", refundable_usd: 32 },
        }],
        answer: "We received it on Wednesday. Would you prefer $32 in store credit or a refund to your card?",
      },
      {
        question: "My card, thanks.",
        calls: [{
          name: "issue_refund", ms: 412, input: { return_id: "R-790", amount_usd: 32, method: "original" },
          output: { status: 200, payment_status: "succeeded", receipt: "RF-1136", amount_usd: 32 },
        }],
        answer: "We’ve refunded $32 to your card. Your receipt number is RF-1136. Allow 3–5 business days for it to appear.",
      },
    ],
    check: "Refund confirmation",
    finding: "The payment succeeded. Both the amount and receipt number match the agent’s reply.",
  },
  {
    title: "Split delivery",
    agent: "shipping-agent",
    turns: [
      {
        question: "Only the lamp arrived today. Where’s the shade? It’s order NS-4816.",
        calls: [
          { name: "list_shipments", ms: 85, input: { order: "NS-4816" },
            output: { lamp: "PK-704", shade: "PK-705" } },
          { name: "track_parcel", ms: 231, input: { parcel: "PK-705" },
            output: { status: "in_transit", eta: "Friday", window: "14:00–18:00" } },
        ],
        answer: "The shade shipped separately in parcel PK-705. It’s on the way and should arrive Friday between 2 and 6 pm.",
      },
      {
        question: "Does someone need to sign for it?",
        calls: [{
          name: "delivery_options", ms: 134, input: { parcel: "PK-705" },
          output: { signature_required: false, leave_at_door: true },
        }],
        answer: "No signature needed. The courier can leave the shade at your door.",
      },
    ],
    check: "Delivery details",
    finding: "The agent looked up the correct parcel and used its delivery window and signature policy.",
  },
];
