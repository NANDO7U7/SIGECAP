const usdFormatter = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

function formatUsd(value) {
  const amount = Number(value);
  return usdFormatter.format(Math.abs(amount) >= 0.005 ? amount : 0);
}
