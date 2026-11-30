import {test} from 'node:test'
import assert from 'node:assert/strict'
import {requestErrorMessage} from '../src/common/requestErrorMessage.js'

test('validation messages exclude input, context and arbitrary response objects',()=>{
 const error={response:{data:{detail:[null,{msg:'Project name is too long',input:'private-input',ctx:{secret:'private-context'}},{msg:{unrecognized:'private-object'}},{msg:'Choose a model'}]}}}
 assert.equal(requestErrorMessage(error),'Project name is too long; Choose a model')
 assert.equal(requestErrorMessage({response:{data:{detail:{input:'private-input'}}}},'Try again'),'Try again')
})
test('ordinary API strings, network messages and absent errors stay plain bounded text',()=>{
 assert.equal(requestErrorMessage({response:{data:{detail:'Approval is required'}}}),'Approval is required')
 assert.equal(requestErrorMessage(new Error('Network unavailable')),'Network unavailable')
 assert.equal(requestErrorMessage(null,'Try again'),'Try again')
 assert.equal(requestErrorMessage({response:{data:{detail:'x'.repeat(5000)}}}).length,4000)
})
