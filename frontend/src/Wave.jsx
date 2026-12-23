import { memo } from 'react'

// A folded ribbon of fine paths. The tight folds collect more light.
export const Wave = memo(function Wave() {
  return <svg className="wave" viewBox="0 0 1100 200" preserveAspectRatio="none" aria-hidden="true">
    <defs>
      <linearGradient id="fiber">
        <stop stopColor="#aafa52" stopOpacity="0"/>
        <stop offset=".25" stopColor="#84f333" stopOpacity=".35"/>
        <stop offset=".48" stopColor="#b6ff51" stopOpacity=".9"/>
        <stop offset=".71" stopColor="#6fdd35" stopOpacity=".45"/>
        <stop offset="1" stopColor="#beff48" stopOpacity=".9"/>
      </linearGradient>
      <pattern id="dust" width="13" height="13" patternUnits="userSpaceOnUse">
        <circle cx="3" cy="3" r=".8" fill="#b0ff6b" opacity=".18"/>
      </pattern>
    </defs>
    <rect width="100%" height="100%" fill="url(#dust)"/>
    {Array.from({length: 88}, (_, i) => {
      const t = i / 87
      return <path key={i} stroke="url(#fiber)" strokeWidth={i < 60 ? 1.25 : .75} opacity={0.3 + 0.65 * t}
        strokeDasharray={i < 60 ? '1 4' : undefined} fill="none"
        d={`M0 ${132 - t * 70} C245 ${5 + t * 195} 330 ${235 - t * 144} ${483 + t * 48} ${84 - t * 39}
          S785 ${-54 + t * 294} 961 ${146 - t * 95} S1160 ${-118 + t * 90} 1210 24`}/>
    })}
  </svg>
})
