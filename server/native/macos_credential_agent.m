// Stable local credential agent. No network, settings files, arbitrary services,
// arbitrary callers, credential logging, or changes to existing keychain ACLs.
#import <Foundation/Foundation.h>
#import <Security/Security.h>
#include <unistd.h>
#ifndef MINGYAN_PARENT_REQUIREMENT
#error A certificate-pinned parent requirement must be supplied at build time.
#endif
#ifndef MINGYAN_CREDENTIAL_SERVICE
#error A credential service must be supplied at build time.
#endif
static void reply(NSDictionary *value) {
 NSData *data=[NSJSONSerialization dataWithJSONObject:value options:0 error:nil];
 [[NSFileHandle fileHandleWithStandardOutput] writeData:data];
}
int main(void) { @autoreleasepool {
 NSDictionary *attributes=@{(__bridge id)kSecGuestAttributePid:@(getppid())};
 SecCodeRef parent=NULL;SecRequirementRef requirement=NULL;
 OSStatus status=SecCodeCopyGuestWithAttributes(NULL,(__bridge CFDictionaryRef)attributes,kSecCSDefaultFlags,&parent);
 if(status==errSecSuccess)status=SecRequirementCreateWithString(CFSTR(MINGYAN_PARENT_REQUIREMENT),kSecCSDefaultFlags,&requirement);
 if(status==errSecSuccess)status=SecCodeCheckValidity(parent,kSecCSStrictValidate,requirement);
 if(parent)CFRelease(parent);if(requirement)CFRelease(requirement);
 if(status!=errSecSuccess){reply(@{@"ok":@NO,@"code":@"caller_rejected"});return 1;}
#ifdef MINGYAN_TEST_NO_UI
 SecKeychainSetUserInteractionAllowed(false);
#endif
 NSMutableData *input=[NSMutableData data];
 while(input.length<=65536){
  NSData *part=[[NSFileHandle fileHandleWithStandardInput] readDataOfLength:MIN((NSUInteger)4096,65537-input.length)];
  if(part.length==0)break;[input appendData:part];
 }
 if(input.length==0||input.length>65536){reply(@{@"ok":@NO,@"code":@"invalid_request"});return 1;}
 id object=[NSJSONSerialization JSONObjectWithData:input options:0 error:nil];
 if(![object isKindOfClass:NSDictionary.class]){reply(@{@"ok":@NO,@"code":@"invalid_request"});return 1;}
 NSDictionary *request=object;NSString *name=request[@"name"],*operation=request[@"operation"];
 if(![name isKindOfClass:NSString.class]||![@[@"text-model-api-key",@"image-model-api-key",@"video-model-api-key"] containsObject:name]){reply(@{@"ok":@NO,@"code":@"account_rejected"});return 1;}
 NSDictionary *query=@{(__bridge id)kSecClass:(__bridge id)kSecClassGenericPassword,
  (__bridge id)kSecAttrService:@MINGYAN_CREDENTIAL_SERVICE,(__bridge id)kSecAttrAccount:name};
 if([operation isEqual:@"get"]){
  NSMutableDictionary *read=[query mutableCopy];read[(__bridge id)kSecReturnData]=@YES;read[(__bridge id)kSecMatchLimit]=(__bridge id)kSecMatchLimitOne;
  CFTypeRef result=NULL;status=SecItemCopyMatching((__bridge CFDictionaryRef)read,&result);
  if(status==errSecItemNotFound){reply(@{@"ok":@YES,@"value":NSNull.null});return 0;}
  if(status==errSecSuccess && result && CFGetTypeID(result)==CFDataGetTypeID()){
   NSString *value=[[NSString alloc] initWithData:(__bridge NSData *)result encoding:NSUTF8StringEncoding];CFRelease(result);
   if(value){reply(@{@"ok":@YES,@"value":value});return 0;}
  }else if(result)CFRelease(result);
 }else if([operation isEqual:@"set"]){
  NSString *value=request[@"value"];
  if(![value isKindOfClass:NSString.class]||value.length==0||value.length>16384){reply(@{@"ok":@NO,@"code":@"invalid_value"});return 1;}
  NSData *bytes=[value dataUsingEncoding:NSUTF8StringEncoding];
  status=SecItemUpdate((__bridge CFDictionaryRef)query,(__bridge CFDictionaryRef)@{(__bridge id)kSecValueData:bytes});
  if(status==errSecItemNotFound){NSMutableDictionary *add=[query mutableCopy];add[(__bridge id)kSecValueData]=bytes;status=SecItemAdd((__bridge CFDictionaryRef)add,NULL);}
  if(status==errSecSuccess){reply(@{@"ok":@YES});return 0;}
#ifdef MINGYAN_TEST_NO_UI
 }else if([operation isEqual:@"delete"]){
  status=SecItemDelete((__bridge CFDictionaryRef)query);if(status==errSecSuccess){reply(@{@"ok":@YES});return 0;}
#endif
 }else {reply(@{@"ok":@NO,@"code":@"operation_rejected"});return 1;}
 reply(@{@"ok":@NO,@"code":@"keychain_unavailable",@"status":@(status)});return 1;
}}
