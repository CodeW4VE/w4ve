// Two vanilla TCP players on two real servers of one community, inside the
// network-none disposable fixture. Never a public server.
//
// Alice is on smp (the server the hub lives next to), Bob on cmp (the one
// that joined with `w4ve join`). Neither has the mod: what they read is what
// any player without WaveChat reads.
const mineflayer = require('/qa/node/node_modules/mineflayer')
const { once } = require('node:events')
const fs = require('node:fs')

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))
const bots = new Set()
const steps = {}
let stage = 'joining'

function finish (ok, extra = {}) {
  fs.writeFileSync('/qa/work/actors-done.json', JSON.stringify({ ok, stage, steps, ...extra }))
  for (const bot of bots) bot.end()
  process.exit(ok ? 0 : 1)
}
const timer = setTimeout(() => finish(false, { timeout: true }), 180000)

async function join (username, port) {
  // Same recipe-frame workaround as bridge_game_actors.cjs: chat is what is
  // tested here, not inventories.
  const customPackets = { '1.21': { play: { toClient: { types: { packet_declare_recipes: 'restBuffer' } } } } }
  const bot = mineflayer.createBot({ host: '127.0.0.1', port, version: '1.21', username, auth: 'offline', customPackets })
  bots.add(bot)
  bot.lines = []
  bot.colors = {}
  bot.on('message', message => {
    const text = message.toString()
    bot.lines.push(text)
    // The colour of the [tag], as the server drew it.
    const parts = [message, ...(message.extra || [])]
    const tag = parts.find(part => typeof part.text === 'string' && /^\[[^\]]+\] $/.test(part.text))
    if (tag) bot.colors[text] = tag.color
  })
  bot.on('error', error => finish(false, { error: String(error) }))
  bot.on('kicked', reason => finish(false, { kicked: String(reason) }))
  await once(bot, 'spawn')
  bot.physicsEnabled = false
  return bot
}

async function sees (bot, wanted, what, seconds = 20) {
  const deadline = Date.now() + seconds * 1000
  while (Date.now() < deadline) {
    const line = bot.lines.find(text => typeof wanted === 'string' ? text === wanted : wanted.test(text))
    if (line) return line
    await sleep(100)
  }
  throw new Error('no ' + what + '; last lines: ' + bot.lines.slice(-4).join(' | '))
}

async function neverSees (bot, marker, seconds) {
  await sleep(seconds * 1000)
  const line = bot.lines.find(text => text.includes(marker))
  if (line) throw new Error('saw what was hidden: ' + line)
}

async function main () {
  const alice = await join('BridgeQA_A', 25565)
  const bob = await join('BridgeQA_B', 25566)
  // Both servers learn their rosters on their next relay tick.
  await sleep(4000)

  stage = 'join-line'
  // The way ChatBridge has always told the other servers.
  steps.joinLine = await sees(alice, '[cmp] BridgeQA_B joined cmp', 'join line from cmp')

  stage = 'cmp-to-smp'
  bob.chat('QA_FROM_CMP')
  steps.cmpToSmp = await sees(alice, '[cmp] <BridgeQA_B> QA_FROM_CMP', 'cmp chat on smp')
  if (alice.colors[steps.cmpToSmp] !== 'light_purple') throw new Error('cmp tag colour: ' + alice.colors[steps.cmpToSmp])

  stage = 'smp-to-cmp'
  alice.chat('QA_FROM_SMP')
  steps.smpToCmp = await sees(bob, '[smp] <BridgeQA_A> QA_FROM_SMP', 'smp chat on cmp')
  if (bob.colors[steps.smpToCmp] !== 'aqua') throw new Error('smp tag colour: ' + bob.colors[steps.smpToCmp])
  steps.colours = 'passed'

  stage = 'no-echo'
  await sleep(3000)
  if (bob.lines.some(text => text.includes('[cmp] <BridgeQA_B> QA_FROM_CMP'))) throw new Error('cmp got its own chat back')
  if (alice.lines.some(text => text.includes('[smp] <BridgeQA_A> QA_FROM_SMP'))) throw new Error('smp got its own chat back')
  steps.noEcho = 'passed'

  stage = 'list'
  bob.chat('/chat')
  steps.list = await sees(bob, /Chat from the other servers:\s+smp\s+shown/, '/chat list')

  stage = 'unknown-server'
  await sleep(1100)
  bob.chat('/chat nope off')
  steps.unknown = await sees(bob, /There is no server called nope\. The others are: smp\./, 'unknown server answer')

  stage = 'hide'
  await sleep(1100)
  bob.chat('/chat smp off')
  steps.hide = await sees(bob, /You will not see smp's chat here until you leave\./, 'hide confirmation')
  alice.chat('QA_HIDDEN')
  await neverSees(bob, 'QA_HIDDEN', 8)
  steps.hidden = 'passed'

  stage = 'show-again'
  bob.chat('/chat smp on')
  steps.show = await sees(bob, "You see smp's chat here again.", 'show confirmation')
  alice.chat('QA_SHOWN_AGAIN')
  steps.shownAgain = await sees(bob, '[smp] <BridgeQA_A> QA_SHOWN_AGAIN', 'chat after showing again')

  stage = 'off-forever'
  // The words MineWave players already use with !!chat.
  await sleep(1100)
  bob.chat('/chat smp off forever')
  steps.forever = await sees(bob, /You will not see smp's chat here, also next time\./, 'off forever')
  await sleep(1100)
  bob.chat('/chat list')
  steps.listForever = await sees(bob, /smp\s+hidden for good/, '/chat list after forever')
  alice.chat('QA_FOREVER_HIDDEN')
  await neverSees(bob, 'QA_FOREVER_HIDDEN', 6)
  await sleep(1100)
  bob.chat('/chat smp on')
  await sees(bob, /You see smp's chat here again\./, 'show after forever')

  stage = 'hide-then-leave'
  await sleep(1100)
  // Only this answer counts: the first hide's line is still in his history.
  bob.lines.length = 0
  bob.chat('/chat smp off')
  await sees(bob, /until you leave\.\s*\[show again\]/, 'second hide')
  bob.quit()
  bots.delete(bob)
  stage = 'leave-line'
  steps.leaveLine = await sees(alice, '[cmp] BridgeQA_B left cmp', 'leave line from cmp')
  // The driver checks the hub forgot Bob's "until you leave" choice.
  await sleep(4000)
  fs.writeFileSync('/qa/work/bob-left.txt', 'left')

  stage = 'done'
  clearTimeout(timer)
  finish(true, { alice: alice.lines.slice(-20), bob: bob.lines.slice(-20) })
}

main().catch(error => finish(false, { error: String(error && error.message || error) }))
