import React from "react";

export default function Brand() {
  return (
    <span className="brand-wordmark">
      <svg
        width="32"
        height="32"
        viewBox="0 0 32 32"
        aria-hidden="true"
        fill="#ff5715"
      >
        <path
          fillRule="evenodd"
          d="M16 0 30 8v16l-14 8L2 24V8Zm0 7L8 11.5v9l8 4.5 8-4.5v-9Z"
        />
        <path d="m16 10 5 3v6l-5 3-5-3v-6Z" />
      </svg>
      Oryveta
    </span>
  );
}
