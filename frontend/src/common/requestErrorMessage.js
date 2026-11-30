// Keep API errors renderable without exposing rejected inputs or response bodies.
export function requestErrorMessage(error, fallback='The request failed. Check the connection and try again.') {
 const text=value=>typeof value==='string'&&value.trim()?value:null
 const detail=error?.response?.data?.detail
 const messages=Array.isArray(detail)?detail.map(item=>text(item?.msg)).filter(Boolean):[]
 return (text(detail)||messages.join('; ')||text(error?.message)||fallback).slice(0,4000)
}
