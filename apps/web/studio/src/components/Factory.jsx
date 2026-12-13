import React, { useId } from "react";
import {
  Check,
  Braces,
  GitBranch,
  Box,
  Layers,
  LockKeyhole,
  Blocks,
  MessageCircle,
  Activity,
  FolderGit2,
} from "lucide-react";

const symbols = {
  about: Blocks,
  evolve: GitBranch,
  new: Box,
  pricing: Layers,
  signin: LockKeyhole,
  workspace: Blocks,
  chats: MessageCircle,
  projects: FolderGit2,
  activity: Activity,
};

// A single static vector layer per ribbon. Only their transforms animate.
function Ribbon({ flip, paint }) {
  return (
    <g transform={flip ? "translate(1200 0) scale(-1 1)" : undefined}>
      <g className="ribbon" fill="none" stroke={paint}>
        {Array.from({ length: 32 }, (_, i) => (
          <path
            key={i}
            strokeWidth={1.4 + i * 0.025}
            d={`M-90 ${90 + i * 6} C190 ${-105 + i * 11} 260 ${470 - i * 6} 600 ${175 + i * 1.5}`}
          />
        ))}
      </g>
    </g>
  );
}

export default function Factory({ kind = "overview" }) {
  const id = useId().replace(/[^a-z0-9]/gi, "");
  const url = (name) => `url(#${id}-${name})`;
  const Icon = symbols[kind] || Braces;
  const warm = kind === "new" || kind === "pricing" || kind === "chats";
  const colors = {
    mint: ["#81f8cc", "#12be96", "#007f77"],
    sun: ["#ffd079", "#ff8154", "#ef5127"],
    glass: ["#ffffff", "#fafffc", "#ddf7ed"],
    ink: ["#244f49", "#0c3936", "#072825"],
  };
  const tile =
    "M-138 0 Q-138 -10 -120 -19L-24 -68Q0 -80 24 -68L120 -19Q156 0 120 19L24 68Q0 80 -24 68L-120 19Q-138 10 -138 0Z";
  return (
    <svg
      className="factory"
      viewBox="0 0 1200 390"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        {Object.entries(colors).map(([name, stops]) => (
          <linearGradient key={name} id={id + "-" + name} x2=".85" y2=".6">
            {stops.map((color, i) => (
              <stop key={color} offset={i / 2} stopColor={color} />
            ))}
          </linearGradient>
        ))}
        <radialGradient id={id + "-shadow"}>
          <stop stopColor="#175b4a" stopOpacity=".26" />
          <stop offset="1" stopColor="#175b4a" stopOpacity="0" />
        </radialGradient>
      </defs>
      {kind === "overview" ? (
        <>
          <Ribbon paint={url("mint")} />
          <Ribbon flip paint={url("sun")} />
          <ellipse cx="600" cy="300" rx="235" ry="70" fill={url("shadow")} />
          <g transform="translate(600 250)">
            {["ink", warm ? "mint" : "sun", warm ? "sun" : "mint", "glass"].map(
              (fill, i) => (
                <g key={fill} transform={`translate(0 ${-i * 44})`}>
                  <g className={"plate plate-" + i}>
                    <path
                      d="M-138 0v14Q-138 24 -120 33L-24 82Q0 94 24 82L120 33Q138 24 138 14V0Z"
                      fill={url(fill)}
                    />
                    <path
                      d="M-138 0v14Q-138 24 -120 33L-24 82Q0 94 24 82L120 33Q138 24 138 14V0Z"
                      fill="#083b32"
                      opacity=".17"
                    />
                    <path
                      d={tile}
                      fill={url(fill)}
                      stroke="white"
                      strokeOpacity=".72"
                      strokeWidth="2"
                    />
                    {i === 3 && (
                      <g transform="matrix(.91 .46 -.91 .46 0 0)">
                        <Icon
                          x="-40"
                          y="-40"
                          width="80"
                          height="80"
                          color={warm ? "#d54a1a" : "#087764"}
                          strokeWidth={2.25}
                        />
                      </g>
                    )}
                  </g>
                </g>
              ),
            )}
          </g>
        </>
      ) : (
        <Diagram kind={kind} Icon={Icon} warm={warm} url={url} />
      )}
    </svg>
  );
}

function Diagram({ kind, Icon, warm, url }) {
  const color = warm ? "sun" : "mint";
  const secondary = warm ? "mint" : "sun";
  const isWorkflow = kind === "evolve" || kind === "new";
  return (
    <g transform="translate(600 190)">
      <ellipse cy="140" rx="300" ry="45" fill={url("shadow")} />
      {isWorkflow ? (
        <>
          <rect
            className="plate"
            x="-238"
            y="-142"
            width="476"
            height="274"
            rx="30"
            fill={url("glass")}
            stroke="#bdd9d1"
            strokeWidth="3"
          />
          {[-196, -172, -148].map((x, i) => (
            <circle
              key={x}
              cx={x}
              cy="-110"
              r="7"
              fill={i === 0 ? "#ff864c" : "#9adcc7"}
            />
          ))}
          <path d="M-238 -79H238" stroke="#bfdad1" strokeWidth="3" />
          {warm ? (
            <g className="plate plate-2">
              <rect
                x="-202"
                y="-48"
                rx="15"
                width="120"
                height="145"
                fill={url("sun")}
              />
              <rect
                x="-60"
                y="-48"
                rx="15"
                width="264"
                height="67"
                fill={url("mint")}
              />
              <rect
                x="-60"
                y="38"
                rx="15"
                width="121"
                height="59"
                fill="#abcfc2"
              />
              <rect
                x="83"
                y="38"
                rx="15"
                width="121"
                height="59"
                fill="#ffd1a6"
              />
            </g>
          ) : (
            <>
              <path
                pathLength="1"
                className="diagram-line"
                d="M-182 43H172M-138 43Q-100 43 -70 -2T0 -44H34Q74 -44 92 0T148 43"
                fill="none"
                stroke="#169f85"
                strokeWidth="12"
                strokeLinecap="round"
              />
              {[-180, -114, 14, 125, 177].map((x, i) => (
                <circle
                  key={x}
                  cx={x}
                  cy={i === 2 ? -44 : 43}
                  r="16"
                  fill="white"
                  stroke={i === 2 ? "#ed6a34" : "#087761"}
                  strokeWidth="10"
                />
              ))}
            </>
          )}
          <g transform="translate(215 -105)">
            <g className="plate plate-3">
              <circle r="62" fill={url(color)} />
              <Icon x="-31" y="-31" width="62" height="62" color="white" />
            </g>
          </g>
        </>
      ) : kind === "pricing" ? (
        <>
          {[-1, 0, 1].map((i) => (
            <g
              key={i}
              transform={`translate(${i * 152} ${i === 0 ? -15 : 26}) rotate(${i * 10})`}
            >
              <g className={"plate plate-" + (i + 2)}>
                <rect
                  x="-92"
                  y="-120"
                  width="184"
                  height="240"
                  rx="24"
                  fill={url(i === 0 ? "glass" : i < 0 ? "mint" : "sun")}
                  stroke="#ffffff"
                  strokeWidth="3"
                />
                <Check
                  x="-35"
                  y="-76"
                  width="70"
                  height="70"
                  color={i === 0 ? "#087761" : "white"}
                />
                <path
                  d="M-47 33H47M-47 65H12"
                  stroke={i === 0 ? "#087761" : "white"}
                  strokeWidth="13"
                  strokeLinecap="round"
                />
              </g>
            </g>
          ))}
        </>
      ) : (
        <>
          {[0, 1, 2].map((i) => (
            <ellipse
              key={i}
              rx={215 + i * 41}
              ry={83 + i * 28}
              transform={`rotate(${i * 20 - 20})`}
              fill="none"
              stroke={url(color)}
              strokeWidth="3"
              opacity=".6"
            />
          ))}
          <g className="plate plate-3">
            <rect
              x="-99"
              y="-99"
              width="198"
              height="198"
              rx="60"
              fill={url(color)}
              stroke="white"
              strokeWidth="4"
            />
            <Icon
              x="-54"
              y="-54"
              width="108"
              height="108"
              color="white"
              strokeWidth="1.6"
            />
          </g>
          <circle cx="-216" cy="-77" r="34" fill={url(secondary)} />
          <circle cx="233" cy="105" r="23" fill={url(color)} />
        </>
      )}
    </g>
  );
}
